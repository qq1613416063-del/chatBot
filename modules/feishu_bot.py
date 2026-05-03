import asyncio
import json
import logging
import yaml
import time
import requests
from typing import Optional, Dict, Any, List, Tuple
from pathlib import Path
from aiohttp import web

from .pm2_manager import PM2Manager

logger = logging.getLogger(__name__)

# 飞书单用户会话最多保留的消息条数（不含 system，仅 user/assistant）
_AGENT_SESSION_MAX = 40

# 避免浏览器 / DevTools 在开发时缓存旧版 JSON；可在 Network 里看 Response Headers 确认新版本
_API_JSON_HEADERS = {
    'Cache-Control': 'no-store, no-cache, must-revalidate, max-age=0',
    'Pragma': 'no-cache',
    'X-API-Revision': '2',
}


@web.middleware
async def _feishu_cors_middleware(request, handler):
    """允许本地 file:// 或其它端口页面调用本服务 API（避免浏览器拦截导致「像 404」）。"""
    cors = {
        'Access-Control-Allow-Origin': '*',
        'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
        'Access-Control-Allow-Headers': 'Content-Type',
    }
    if request.method == 'OPTIONS':
        return web.Response(text='', headers=cors)
    resp = await handler(request)
    for k, v in cors.items():
        resp.headers[k] = v
    return resp


def _build_model_entry(provider: str, model_id: str, label: str = '') -> Dict[str, str]:
    provider_text = str(provider or 'openrouter').strip().lower() or 'openrouter'
    model_text = str(model_id or '').strip()
    label_text = str(label or '').strip()
    return {
        'provider': provider_text,
        'id': model_text,
        'label': label_text,
    }


def _normalize_model_entries(models, fallback_provider: str, fallback_model: str) -> List[Dict[str, str]]:
    normalized: List[Dict[str, str]] = []
    seen = set()

    if isinstance(models, list):
        for item in models:
            if not isinstance(item, dict):
                continue
            entry = _build_model_entry(item.get('provider'), item.get('id') or item.get('model'), item.get('label'))
            if not entry['id']:
                continue
            key = (entry['provider'], entry['id'])
            if key in seen:
                continue
            seen.add(key)
            normalized.append(entry)

    fallback = _build_model_entry(fallback_provider, fallback_model)
    if fallback['id']:
        key = (fallback['provider'], fallback['id'])
        if key not in seen:
            normalized.insert(0, fallback)

    return normalized


def _default_feishu_config() -> Dict[str, Any]:
    return {
        'enabled': False,
        'app_id': '',
        'app_secret': '',
        'bot_name': 'aibot',
        'verification_token': '',
        'encrypt_key': '',
        'listen_host': '0.0.0.0',
        'listen_port': 8081,
        'url_prefix': '',
    }


def _default_qq_config() -> Dict[str, Any]:
    return {
        'enabled': False,
        'ws_host': '127.0.0.1',
        'ws_port': 8080,
        'bot_qq': '',
        'access_token': '',
        'go_cqhttp_path': './go-cqhttp',
    }


def _default_dingtalk_config() -> Dict[str, Any]:
    return {
        'enabled': False,
        'bot_name': 'dingtalk-bot',
        'listen_host': '0.0.0.0',
        'listen_port': 8082,
        'callback_path': '/dingtalk/callback',
        'client_id': '',
        'client_secret': '',
        'app_key': '',
        'app_secret': '',
        'token': '',
        'secret': '',
        'robot_code': '',
    }


def _safe_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _merge_secret(existing: Any, new_value: Any) -> str:
    new_text = str(new_value or '').strip()
    if new_text:
        return new_text
    return str(existing or '')


def _dashboard_config_from_file(config: Dict[str, Any]) -> Dict[str, Any]:
    ai_config = dict(config.get('ai', {}) or {})
    provider = (ai_config.get('provider') or 'openrouter').strip().lower() or 'openrouter'
    model = (ai_config.get('model') or '').strip()
    models = _normalize_model_entries(ai_config.get('models'), provider, model)

    feishu_config = {**_default_feishu_config(), **dict(config.get('feishu', {}) or {})}
    qq_config = {**_default_qq_config(), **dict(config.get('qq', {}) or {})}
    dingtalk_config = {**_default_dingtalk_config(), **dict(config.get('dingtalk', {}) or {})}

    return {
        'environment': (config.get('app') or {}).get('environment', ''),
        'ai': {
            'enabled': bool(ai_config.get('enabled', True)),
            'provider': provider,
            'model': model,
            'api_key': ai_config.get('api_key', ''),
            'http_referer': ai_config.get('http_referer', 'https://zj666.fun'),
            'system_prompt': ai_config.get('system_prompt', ''),
            'temperature': ai_config.get('temperature', 0.7),
            'max_tokens': ai_config.get('max_tokens', 1000),
            'models': models,
        },
        'feishu': feishu_config,
        'qq': qq_config,
        'dingtalk': dingtalk_config,
    }


def _format_chat_api_error(provider: str, status: int, result) -> str:
    """把厂商 JSON 错误转成可读说明（避免整段 dict 糊在 UI 上）。"""
    if not isinstance(result, dict):
        return f'请求失败 (HTTP {status}): {result}'
    err = result.get('error')
    if isinstance(err, dict):
        msg = err.get('message') or str(err)
        code = err.get('code', '')
    else:
        msg = str(err) if err else str(result)
        code = ''
    tail = f' [code={code}]' if code not in (None, '', msg) else ''

    if provider == 'openrouter' and status == 401:
        return (
            'OpenRouter 返回 401：当前 API Key 无效、已撤销，或与 OpenRouter 账号不匹配（'
            f'User not found 即此含义）。\n'
            '请到 https://openrouter.ai/keys 新建 Key，在「配置」里完整粘贴后保存；Key 应以 sk-or-v1- 开头，勿含首尾空格。\n'
            f'接口原文: {msg}{tail}'
        )
    return f'请求失败 (HTTP {status}): {msg}{tail}'


class FeishuBot:
    """飞书机器人：HTTP 事件回调 + Dashboard；对话为可配置 Prompt 的 LLM Agent（与面板共用 config.ai）。"""

    def __init__(self, config_path: str = None):
        self.config_path = Path(config_path) if config_path else Path(__file__).parent.parent / 'config.yaml'
        self.config = self._load_config(str(self.config_path))
        self.feishu_config = self.config.get('feishu', {})

        self.app_id = self.feishu_config.get('app_id', '')
        self.app_secret = self.feishu_config.get('app_secret', '')
        self.bot_name = self.feishu_config.get('bot_name', '部署机器人')
        self.verification_token = self.feishu_config.get('verification_token', '')
        self.encrypt_key = self.feishu_config.get('encrypt_key', '')
        self.listen_host = self.feishu_config.get('listen_host', '0.0.0.0')
        self.listen_port = self.feishu_config.get('listen_port', 8081)
        raw_prefix = (self.feishu_config.get('url_prefix') or '').strip()
        if raw_prefix and not raw_prefix.startswith('/'):
            raw_prefix = '/' + raw_prefix
        self._http_url_prefix = raw_prefix.rstrip('/') if raw_prefix else ''

        self.is_running = False
        self.access_token = None
        self.token_expire_time = 0

        self._message_ttl = 300
        self._seen_messages: Dict[str, float] = {}
        self._agent_sessions: Dict[str, List[Dict[str, str]]] = {}
        self._bot_process_name = 'wechat-bot'

    def _load_seen_messages(self):
        """从文件加载已处理消息"""
        try:
            import os
            seen_file = Path(__file__).parent.parent / 'logs' / 'seen_messages.json'
            if seen_file.exists():
                with open(seen_file, 'r', encoding='utf-8') as f:
                    self._seen_messages = json.load(f)
                now = time.time()
                self._seen_messages = {
                    k: v for k, v in self._seen_messages.items()
                    if now - v < self._message_ttl
                }
                logger.info(f'Loaded {len(self._seen_messages)} seen messages')
        except Exception as e:
            logger.error(f'Error loading seen messages: {e}')

    def _save_seen_messages(self):
        """保存已处理消息到文件"""
        try:
            import os
            seen_file = Path(__file__).parent.parent / 'logs' / 'seen_messages.json'
            seen_file.parent.mkdir(parents=True, exist_ok=True)
            with open(seen_file, 'w', encoding='utf-8') as f:
                json.dump(self._seen_messages, f)
        except Exception as e:
            logger.error(f'Error saving seen messages: {e}')

    def _load_config(self, config_path: Optional[str]) -> Dict[str, Any]:
        """加载配置文件"""
        if config_path is None:
            config_path = Path(__file__).parent.parent / 'config.yaml'

        p = Path(config_path)
        if p.exists():
            with open(p, 'r', encoding='utf-8') as f:
                return yaml.safe_load(f) or {}
        return {}

    async def initialize(self):
        """初始化飞书机器人"""
        logger.info('Initializing Feishu bot...')

        if not self.app_id or not self.app_secret:
            logger.error('Feishu app_id or app_secret not configured!')
            return

        self._load_seen_messages()
        await self.get_access_token()
        logger.info('Feishu bot initialized')

    async def get_access_token(self) -> str:
        """获取 access_token"""
        if self.access_token and time.time() < self.token_expire_time - 60:
            return self.access_token

        url = "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal"
        headers = {"Content-Type": "application/json"}
        data = {
            "app_id": self.app_id,
            "app_secret": self.app_secret
        }

        try:
            response = requests.post(url, headers=headers, json=data, timeout=10)
            result = response.json()

            if result.get('code') == 0:
                self.access_token = result['tenant_access_token']
                self.token_expire_time = time.time() + result.get('expire', 7200)
                logger.info('Got Feishu access token')
                return self.access_token
            else:
                logger.error(f'Failed to get access token: {result}')
                return None
        except Exception as e:
            logger.error(f'Error getting access token: {e}')
            return None

    async def start(self):
        """启动飞书机器人 HTTP 回调服务器"""
        if not self.access_token:
            await self.initialize()

        self.is_running = True
        p = self._http_url_prefix
        logger.info(
            'Feishu bot HTTP server on %s:%s (url_prefix=%r)',
            self.listen_host,
            self.listen_port,
            p or '/',
        )

        app = web.Application(middlewares=[_feishu_cors_middleware])

        def route(path: str) -> str:
            return f'{p}{path}' if p else path

        app.add_routes([web.get(route('/dashboard'), self._handle_dashboard)])
        app.add_routes([web.get(route('/api/config'), self._handle_get_config)])
        app.add_routes([web.post(route('/api/config'), self._handle_save_config)])
        app.add_routes([web.get(route('/api/dashboard/config'), self._handle_dashboard_get_config)])
        app.add_routes([web.post(route('/api/dashboard/config'), self._handle_dashboard_save_config)])
        app.add_routes([web.get(route('/api/dashboard/status'), self._handle_dashboard_status)])
        app.add_routes([web.post(route('/api/dashboard/restart'), self._handle_dashboard_restart)])
        app.add_routes([web.post(route('/api/dashboard/test-chat'), self._handle_dashboard_test_chat)])
        app.add_routes([web.post(route('/api/dashboard/test-platform'), self._handle_dashboard_test_platform)])
        app.add_routes([web.post(route('/api/restart-bot'), self._handle_restart_bot)])
        app.add_routes([web.post(route('/api/chat'), self._handle_chat)])
        app.add_routes([web.post(route('/api/test'), self._handle_test_message)])
        # 飞书事件 URL 一般为 .../feishu/callback；与 url_prefix 无关，保持该路径
        app.add_routes([web.post('/feishu/callback', self._handle_webhook)])

        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, self.listen_host, self.listen_port)
        await site.start()

        while self.is_running:
            await asyncio.sleep(1)

    async def stop(self):
        """停止飞书机器人"""
        logger.info('Stopping Feishu bot...')
        self.is_running = False
        logger.info('Feishu bot stopped')

    async def _handle_get_config(self, request):
        """兼容旧版前端：返回 AI 配置"""
        config = self._load_config(str(self.config_path))
        dashboard = _dashboard_config_from_file(config)
        ai_config = dashboard['ai']
        return web.json_response({
            'provider': ai_config.get('provider', ''),
            'model': ai_config.get('model', ''),
            'api_key': ai_config.get('api_key', ''),
            'system_prompt': ai_config.get('system_prompt', ''),
            'environment': dashboard.get('environment', ''),
            'models': ai_config.get('models', []),
        }, headers=_API_JSON_HEADERS)

    async def _handle_save_config(self, request):
        """兼容旧版前端：保存 AI 配置"""
        try:
            new_config = await request.json()
            config = self._load_config(str(self.config_path))
            if 'ai' not in config:
                config['ai'] = {}

            provider = (new_config.get('provider') or 'openrouter').strip().lower()
            model = (new_config.get('model') or '').strip()
            config['ai']['enabled'] = bool(config['ai'].get('enabled', True))
            config['ai']['provider'] = provider
            config['ai']['model'] = model
            config['ai']['models'] = _normalize_model_entries(new_config.get('models'), provider, model)
            config['ai']['api_key'] = _merge_secret(config['ai'].get('api_key', ''), new_config.get('api_key'))
            config['ai']['system_prompt'] = new_config.get('system_prompt', '') or ''

            with open(self.config_path, 'w', encoding='utf-8') as f:
                yaml.dump(config, f, allow_unicode=True, default_flow_style=False, sort_keys=False)

            self.config = config
            dashboard = _dashboard_config_from_file(config)
            return web.json_response({'success': True, 'models': dashboard['ai']['models']}, headers=_API_JSON_HEADERS)
        except Exception as e:
            logger.error(f'Error saving config: {e}')
            return web.json_response({'error': str(e)}, status=500)

    async def _handle_restart_bot(self, request):
        """重启主机器人进程"""
        try:
            pm2_manager = PM2Manager(str(self.config_path))
            result = await pm2_manager.restart_project(self._bot_process_name)
            if result.get('error'):
                return web.json_response({
                    'success': False,
                    'error': result.get('error_message', '重启失败'),
                }, status=500, headers=_API_JSON_HEADERS)
            return web.json_response({
                'success': True,
                'message': result.get('message', '机器人已重启'),
                'status': result.get('status', 'unknown'),
                'process_name': self._bot_process_name,
            }, headers=_API_JSON_HEADERS)
        except Exception as e:
            logger.error(f'Error restarting bot: {e}')
            return web.json_response({'success': False, 'error': str(e)}, status=500, headers=_API_JSON_HEADERS)

    def _refresh_runtime_config(self, config: Dict[str, Any]):
        self.config = config
        self.feishu_config = dict(config.get('feishu', {}) or {})
        self.app_id = self.feishu_config.get('app_id', '')
        self.app_secret = self.feishu_config.get('app_secret', '')
        self.bot_name = self.feishu_config.get('bot_name', '部署机器人')
        self.verification_token = self.feishu_config.get('verification_token', '')
        self.encrypt_key = self.feishu_config.get('encrypt_key', '')
        self.listen_host = self.feishu_config.get('listen_host', '0.0.0.0')
        self.listen_port = _safe_int(self.feishu_config.get('listen_port', 8081), 8081)
        raw_prefix = (self.feishu_config.get('url_prefix') or '').strip()
        if raw_prefix and not raw_prefix.startswith('/'):
            raw_prefix = '/' + raw_prefix
        self._http_url_prefix = raw_prefix.rstrip('/') if raw_prefix else ''

    async def _get_process_status(self) -> Dict[str, Any]:
        pm2_manager = PM2Manager(str(self.config_path))
        return await pm2_manager.get_status(self._bot_process_name)

    async def _build_dashboard_status(self) -> Dict[str, Any]:
        config = self._load_config(str(self.config_path))
        dashboard = _dashboard_config_from_file(config)
        process_status = await self._get_process_status()
        process_payload = {
            'running': bool(process_status.get('success')),
            'status': process_status.get('status', 'offline') if process_status.get('success') else 'offline',
            'message': process_status.get('error_message', '') if process_status.get('error') else process_status.get('message', ''),
            'memory': process_status.get('memory', ''),
            'cpu': process_status.get('cpu', ''),
            'uptime': process_status.get('uptime', ''),
            'restarts': process_status.get('restarts', 0),
            'process_name': self._bot_process_name,
        }

        feishu_cfg = dashboard['feishu']
        qq_cfg = dashboard['qq']
        dingtalk_cfg = dashboard['dingtalk']

        return {
            'process': process_payload,
            'platforms': {
                'feishu': {
                    'enabled': bool(feishu_cfg.get('enabled')),
                    'running': bool(self.is_running and feishu_cfg.get('enabled')),
                    'listen': f"{feishu_cfg.get('listen_host', '0.0.0.0')}:{feishu_cfg.get('listen_port', 8081)}",
                    'path': f"{feishu_cfg.get('url_prefix', '') or ''}/dashboard",
                    'bot_name': feishu_cfg.get('bot_name', ''),
                },
                'qq': {
                    'enabled': bool(qq_cfg.get('enabled')),
                    'running': bool(qq_cfg.get('enabled')),
                    'listen': f"{qq_cfg.get('ws_host', '127.0.0.1')}:{qq_cfg.get('ws_port', 8080)}",
                    'bot_name': qq_cfg.get('bot_qq', ''),
                },
                'dingtalk': {
                    'enabled': bool(dingtalk_cfg.get('enabled')),
                    'running': False,
                    'listen': f"{dingtalk_cfg.get('listen_host', '0.0.0.0')}:{dingtalk_cfg.get('listen_port', 8082)}",
                    'path': dingtalk_cfg.get('callback_path', '/dingtalk/callback'),
                    'bot_name': dingtalk_cfg.get('bot_name', ''),
                },
            },
        }

    async def _test_feishu_platform(self, config: Dict[str, Any]) -> Dict[str, Any]:
        feishu_cfg = {**_default_feishu_config(), **dict(config.get('feishu', {}) or {})}
        app_id = str(feishu_cfg.get('app_id') or '').strip()
        app_secret = str(feishu_cfg.get('app_secret') or '').strip()
        if not app_id or not app_secret:
            return {'success': False, 'message': '缺少 app_id 或 app_secret'}
        try:
            response = requests.post(
                'https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal',
                headers={'Content-Type': 'application/json'},
                json={'app_id': app_id, 'app_secret': app_secret},
                timeout=10,
            )
            result = response.json()
            if response.status_code == 200 and result.get('code') == 0:
                return {'success': True, 'message': '飞书配置有效，可成功获取 tenant_access_token'}
            return {'success': False, 'message': result.get('msg') or str(result)}
        except Exception as e:
            return {'success': False, 'message': str(e)}

    async def _test_qq_platform(self, config: Dict[str, Any]) -> Dict[str, Any]:
        qq_cfg = {**_default_qq_config(), **dict(config.get('qq', {}) or {})}
        host = str(qq_cfg.get('ws_host') or '127.0.0.1').strip() or '127.0.0.1'
        port = _safe_int(qq_cfg.get('ws_port', 8080), 8080)
        if not qq_cfg.get('bot_qq'):
            return {'success': False, 'message': '缺少 bot_qq 配置'}
        try:
            response = requests.get(f'http://{host}:{port}/health', timeout=5)
            if response.status_code == 200:
                return {'success': True, 'message': 'QQ OneBot 健康检查通过', 'detail': response.json()}
            return {'success': False, 'message': f'QQ 健康检查失败，HTTP {response.status_code}'}
        except Exception as e:
            return {'success': False, 'message': f'无法连接 QQ 服务: {e}'}

    async def _test_dingtalk_platform(self, config: Dict[str, Any]) -> Dict[str, Any]:
        dingtalk_cfg = {**_default_dingtalk_config(), **dict(config.get('dingtalk', {}) or {})}
        required = ['client_id', 'client_secret', 'robot_code']
        missing = [key for key in required if not str(dingtalk_cfg.get(key) or '').strip()]
        if missing:
            return {'success': False, 'message': f'缺少字段: {", ".join(missing)}'}
        return {'success': True, 'message': '钉钉配置字段已完整，等待回调服务接入验证'}

    async def _handle_dashboard_get_config(self, request):
        config = self._load_config(str(self.config_path))
        return web.json_response(_dashboard_config_from_file(config), headers=_API_JSON_HEADERS)

    async def _handle_dashboard_save_config(self, request):
        try:
            payload = await request.json()
            config = self._load_config(str(self.config_path))
            app_config = dict(config.get('app', {}) or {})
            ai_payload = dict(payload.get('ai', {}) or {})
            feishu_payload = dict(payload.get('feishu', {}) or {})
            qq_payload = dict(payload.get('qq', {}) or {})
            dingtalk_payload = dict(payload.get('dingtalk', {}) or {})

            provider = (ai_payload.get('provider') or 'openrouter').strip().lower()
            model = (ai_payload.get('model') or '').strip()
            existing_ai = dict(config.get('ai', {}) or {})
            config['app'] = app_config
            config['ai'] = {
                **existing_ai,
                'enabled': bool(ai_payload.get('enabled', True)),
                'provider': provider,
                'model': model,
                'http_referer': ai_payload.get('http_referer', existing_ai.get('http_referer', 'https://zj666.fun')),
                'system_prompt': ai_payload.get('system_prompt', ''),
                'temperature': ai_payload.get('temperature', existing_ai.get('temperature', 0.7)),
                'max_tokens': _safe_int(ai_payload.get('max_tokens', existing_ai.get('max_tokens', 1000)), 1000),
                'models': _normalize_model_entries(ai_payload.get('models'), provider, model),
                'api_key': _merge_secret(existing_ai.get('api_key', ''), ai_payload.get('api_key')),
            }

            existing_feishu = dict(config.get('feishu', {}) or {})
            config['feishu'] = {
                **_default_feishu_config(),
                **existing_feishu,
                'enabled': bool(feishu_payload.get('enabled', False)),
                'app_id': str(feishu_payload.get('app_id', '') or '').strip(),
                'app_secret': _merge_secret(existing_feishu.get('app_secret', ''), feishu_payload.get('app_secret')),
                'bot_name': str(feishu_payload.get('bot_name', 'aibot') or 'aibot').strip(),
                'verification_token': _merge_secret(existing_feishu.get('verification_token', ''), feishu_payload.get('verification_token')),
                'encrypt_key': _merge_secret(existing_feishu.get('encrypt_key', ''), feishu_payload.get('encrypt_key')),
                'listen_host': str(feishu_payload.get('listen_host', '0.0.0.0') or '0.0.0.0').strip(),
                'listen_port': _safe_int(feishu_payload.get('listen_port', 8081), 8081),
                'url_prefix': str(feishu_payload.get('url_prefix', '') or '').strip(),
            }

            existing_qq = dict(config.get('qq', {}) or {})
            config['qq'] = {
                **_default_qq_config(),
                **existing_qq,
                'enabled': bool(qq_payload.get('enabled', False)),
                'ws_host': str(qq_payload.get('ws_host', '127.0.0.1') or '127.0.0.1').strip(),
                'ws_port': _safe_int(qq_payload.get('ws_port', 8080), 8080),
                'bot_qq': str(qq_payload.get('bot_qq', '') or '').strip(),
                'access_token': _merge_secret(existing_qq.get('access_token', ''), qq_payload.get('access_token')),
                'go_cqhttp_path': str(qq_payload.get('go_cqhttp_path', './go-cqhttp') or './go-cqhttp').strip(),
            }

            existing_dingtalk = dict(config.get('dingtalk', {}) or {})
            config['dingtalk'] = {
                **_default_dingtalk_config(),
                **existing_dingtalk,
                'enabled': bool(dingtalk_payload.get('enabled', False)),
                'bot_name': str(dingtalk_payload.get('bot_name', 'dingtalk-bot') or 'dingtalk-bot').strip(),
                'listen_host': str(dingtalk_payload.get('listen_host', '0.0.0.0') or '0.0.0.0').strip(),
                'listen_port': _safe_int(dingtalk_payload.get('listen_port', 8082), 8082),
                'callback_path': str(dingtalk_payload.get('callback_path', '/dingtalk/callback') or '/dingtalk/callback').strip(),
                'client_id': str(dingtalk_payload.get('client_id', '') or '').strip(),
                'client_secret': _merge_secret(existing_dingtalk.get('client_secret', ''), dingtalk_payload.get('client_secret')),
                'app_key': str(dingtalk_payload.get('app_key', '') or '').strip(),
                'app_secret': _merge_secret(existing_dingtalk.get('app_secret', ''), dingtalk_payload.get('app_secret')),
                'token': _merge_secret(existing_dingtalk.get('token', ''), dingtalk_payload.get('token')),
                'secret': _merge_secret(existing_dingtalk.get('secret', ''), dingtalk_payload.get('secret')),
                'robot_code': str(dingtalk_payload.get('robot_code', '') or '').strip(),
            }

            with open(self.config_path, 'w', encoding='utf-8') as f:
                yaml.dump(config, f, allow_unicode=True, default_flow_style=False, sort_keys=False)

            self._refresh_runtime_config(config)
            return web.json_response({'success': True, 'config': _dashboard_config_from_file(config)}, headers=_API_JSON_HEADERS)
        except Exception as e:
            logger.error(f'Error saving dashboard config: {e}')
            return web.json_response({'success': False, 'error': str(e)}, status=500, headers=_API_JSON_HEADERS)

    async def _handle_dashboard_status(self, request):
        try:
            return web.json_response(await self._build_dashboard_status(), headers=_API_JSON_HEADERS)
        except Exception as e:
            logger.error(f'Error getting dashboard status: {e}')
            return web.json_response({'success': False, 'error': str(e)}, status=500, headers=_API_JSON_HEADERS)

    async def _handle_dashboard_restart(self, request):
        try:
            payload = await request.json()
            target = str(payload.get('target') or 'main').strip().lower()
            if target == 'main':
                return await self._handle_restart_bot(request)
            if target in ('feishu', 'qq', 'dingtalk'):
                return web.json_response({
                    'success': True,
                    'message': f'{target} 配置已保存；该平台与主进程同生命周期，请重启主机器人使新配置生效。',
                    'target': target,
                }, headers=_API_JSON_HEADERS)
            return web.json_response({'success': False, 'error': '未知重启目标'}, status=400, headers=_API_JSON_HEADERS)
        except Exception as e:
            logger.error(f'Error restarting dashboard target: {e}')
            return web.json_response({'success': False, 'error': str(e)}, status=500, headers=_API_JSON_HEADERS)

    async def _handle_dashboard_test_chat(self, request):
        try:
            payload = await request.json()
            text = str(payload.get('text') or '你好，请简单介绍一下你当前的身份。').strip()
            content, upstream = await self.agent_chat_completion([{'role': 'user', 'content': text}])
            if upstream is not None:
                return web.json_response({'success': False, 'message': content, 'upstream_status': upstream}, status=502, headers=_API_JSON_HEADERS)
            return web.json_response({'success': True, 'reply': content}, headers=_API_JSON_HEADERS)
        except Exception as e:
            logger.error(f'Error testing chat: {e}')
            return web.json_response({'success': False, 'error': str(e)}, status=500, headers=_API_JSON_HEADERS)

    async def _handle_dashboard_test_platform(self, request):
        try:
            payload = await request.json()
            platform = str(payload.get('platform') or '').strip().lower()
            config = self._load_config(str(self.config_path))
            if platform == 'feishu':
                result = await self._test_feishu_platform(config)
            elif platform == 'qq':
                result = await self._test_qq_platform(config)
            elif platform == 'dingtalk':
                result = await self._test_dingtalk_platform(config)
            else:
                return web.json_response({'success': False, 'error': '未知平台'}, status=400, headers=_API_JSON_HEADERS)
            status = 200 if result.get('success') else 400
            result['platform'] = platform
            return web.json_response(result, status=status, headers=_API_JSON_HEADERS)
        except Exception as e:
            logger.error(f'Error testing platform: {e}')
            return web.json_response({'success': False, 'error': str(e)}, status=500, headers=_API_JSON_HEADERS)

    async def _handle_chat(self, request):
        """聊天 API（与飞书 Agent 使用同一套 LLM 调用）"""
        try:
            data = await request.json()
            messages = data.get('messages', [])

            if not self.config_path.exists():
                return web.json_response({'error': 'Config not found'}, status=500)

            try:
                content, upstream = await self.agent_chat_completion(messages)
                if upstream is not None:
                    return web.json_response(
                        {
                            'content': content,
                            'upstream_status': upstream,
                            'ok': False,
                        },
                        status=502,
                        headers=_API_JSON_HEADERS,
                    )
                return web.json_response(
                    {'content': content, 'ok': True},
                    headers=_API_JSON_HEADERS,
                )
            except Exception as e:
                logger.error(f'Chat error: {e}')
                return web.json_response(
                    {'content': f'抱歉，发生错误：{e}', 'ok': False, 'upstream_status': None},
                    status=500,
                    headers=_API_JSON_HEADERS,
                )

        except Exception as e:
            logger.error(f'Error handling chat: {e}')
            return web.json_response({'error': str(e)}, status=500)

    async def agent_chat_completion(
        self, chat_messages: List[Dict[str, str]]
    ) -> Tuple[str, Optional[int]]:
        """
        按当前 config.yaml 中的 ai 段调用大模型（每次读取磁盘，便于面板保存后立即生效）。
        chat_messages: 不含 system，仅 user / assistant。
        返回 (文本, 上游 HTTP 状态)；成功时第二项为 None，失败时为厂商响应状态码（如 OpenRouter 401）。
        """
        if not self.config_path.exists():
            return '未找到配置文件。', 500

        with open(self.config_path, 'r', encoding='utf-8') as f:
            config = yaml.safe_load(f) or {}

        ai_config = dict(config.get('ai', {}) or {})
        if ai_config.get('api_key') is not None:
            ai_config['api_key'] = str(ai_config['api_key']).strip()
        system_prompt = ai_config.get('system_prompt', '你是一个有帮助的AI助手。')
        full_messages = [{'role': 'system', 'content': system_prompt}] + list(chat_messages)

        provider = (ai_config.get('provider') or 'openrouter').lower()
        if not ai_config.get('api_key'):
            return '请先在控制面板配置 API Key。', 400

        if provider == 'openai':
            return await self._call_openai_api(full_messages, ai_config)
        if provider == 'anthropic':
            return await self._call_anthropic_api(full_messages, ai_config)
        return await self._call_openrouter_api(full_messages, ai_config)
    
    async def _call_openrouter_api(self, messages, ai_config) -> Tuple[str, Optional[int]]:
        """调用 OpenRouter API"""
        import aiohttp

        model = (ai_config.get('model') or 'meta-llama/llama-3.3-70b-instruct:free').strip()
        api_key = (ai_config.get('api_key') or '').strip()
        referer = (ai_config.get('http_referer') or 'https://zj666.fun').strip()
        if not referer.startswith('http'):
            referer = 'https://zj666.fun'

        headers = {
            'Authorization': f'Bearer {api_key}',
            'Content-Type': 'application/json',
            'HTTP-Referer': referer,
            'X-Title': 'Feishu Agent Bot',
        }

        payload = {
            'model': model,
            'messages': messages,
            'temperature': float(ai_config.get('temperature', 0.7)),
        }
        mt = ai_config.get('max_tokens')
        if mt is not None:
            payload['max_tokens'] = int(mt)

        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    'https://openrouter.ai/api/v1/chat/completions',
                    headers=headers,
                    json=payload,
                    timeout=aiohttp.ClientTimeout(total=120)
                ) as response:
                    status = response.status
                    raw = await response.text()
                    try:
                        result = json.loads(raw) if raw.strip() else {}
                    except json.JSONDecodeError:
                        logger.warning('OpenRouter 非 JSON 响应 HTTP %s: %s', status, raw[:800])
                        return (
                            f'调用失败 (HTTP {status}): 响应不是 JSON，前 400 字：{raw[:400]}',
                            status,
                        )

                    if status == 200 and 'choices' in result and len(result['choices']) > 0:
                        msg = result['choices'][0].get('message') or {}
                        text = msg.get('content') or msg.get('reasoning') or str(result)
                        return text, None
                    # 少数情况下厂商 HTTP 200 但正文只有 error、无 choices（仍按失败处理）
                    if isinstance(result, dict) and result.get('error') and not result.get('choices'):
                        err = result['error']
                        try:
                            up_code = int(err['code']) if isinstance(err, dict) and err.get('code') is not None else 502
                        except (TypeError, ValueError):
                            up_code = 502
                        hint = ''
                        if '-free' in model and ':free' not in model:
                            hint = (
                                '\n提示：OpenRouter 免费模型 ID 一般为「...:free」（英文冒号），'
                                '例如 minimax/minimax-m2.5:free，而不是 -free。'
                            )
                        logger.warning(
                            'OpenRouter 200 正文含 error 无 choices model=%s err=%s',
                            model, result.get('error'),
                        )
                        return _format_chat_api_error('openrouter', up_code, result) + hint, up_code
                    hint = ''
                    if '-free' in model and ':free' not in model:
                        hint = (
                            '\n提示：OpenRouter 免费模型 ID 一般为「...:free」（英文冒号），'
                            '例如 minimax/minimax-m2.5:free，而不是 -free。'
                        )
                    logger.warning(
                        'OpenRouter 请求失败 HTTP %s model=%s err=%s',
                        status, model, result.get('error', result) if isinstance(result, dict) else result,
                    )
                    return _format_chat_api_error('openrouter', status, result) + hint, status
        except Exception as e:
            logger.exception('OpenRouter 调用异常')
            return f'调用失败: {e}', 502
    
    async def _call_openai_api(self, messages, ai_config) -> Tuple[str, Optional[int]]:
        """调用 OpenAI API"""
        import aiohttp

        model = (ai_config.get('model') or 'gpt-3.5-turbo').strip()
        api_key = (ai_config.get('api_key') or '').strip()

        headers = {
            'Authorization': f'Bearer {api_key}',
            'Content-Type': 'application/json'
        }

        payload = {
            'model': model,
            'messages': messages,
            'temperature': float(ai_config.get('temperature', 0.7)),
        }
        mt = ai_config.get('max_tokens')
        if mt is not None:
            payload['max_tokens'] = int(mt)

        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    'https://api.openai.com/v1/chat/completions',
                    headers=headers,
                    json=payload,
                    timeout=aiohttp.ClientTimeout(total=120)
                ) as response:
                    status = response.status
                    raw = await response.text()
                    try:
                        result = json.loads(raw) if raw.strip() else {}
                    except json.JSONDecodeError:
                        return f'调用失败 (HTTP {status}): {raw[:400]}', status
                    if status == 200 and 'choices' in result and len(result['choices']) > 0:
                        return result['choices'][0]['message']['content'], None
                    return _format_chat_api_error('openai', status, result), status
        except Exception as e:
            return f'调用失败: {e}', 502
    
    async def _call_anthropic_api(self, messages, ai_config) -> Tuple[str, Optional[int]]:
        """调用 Anthropic API"""
        import aiohttp

        model = (ai_config.get('model') or 'claude-3-haiku').strip()
        api_key = (ai_config.get('api_key') or '').strip()

        headers = {
            'x-api-key': api_key,
            'content-type': 'application/json',
            'anthropic-version': '2023-06-01'
        }

        system_msg = messages[0]['content'] if messages and messages[0]['role'] == 'system' else ''
        filtered_messages = [msg for msg in messages if msg['role'] != 'system']

        max_tokens = int(ai_config.get('max_tokens') or 2048)
        payload = {
            'model': model,
            'max_tokens': max_tokens,
            'temperature': float(ai_config.get('temperature', 0.7)),
            'messages': filtered_messages
        }

        if system_msg:
            payload['system'] = system_msg

        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    'https://api.anthropic.com/v1/messages',
                    headers=headers,
                    json=payload,
                    timeout=aiohttp.ClientTimeout(total=120)
                ) as response:
                    status = response.status
                    raw = await response.text()
                    try:
                        result = json.loads(raw) if raw.strip() else {}
                    except json.JSONDecodeError:
                        return f'调用失败 (HTTP {status}): {raw[:400]}', status
                    if status == 200 and 'content' in result and len(result['content']) > 0:
                        return result['content'][0]['text'], None
                    return _format_chat_api_error('anthropic', status, result), status
        except Exception as e:
            return f'调用失败: {e}', 502

    async def _handle_dashboard(self, request):
        """返回 Dashboard 页面"""
        import pathlib
        dashboard_path = pathlib.Path(__file__).parent.parent / "dashboard.html"
        if dashboard_path.exists():
            return web.FileResponse(
                dashboard_path,
                headers={'Cache-Control': 'no-cache, max-age=0'},
            )
        else:
            return web.Response(text="Dashboard file not found", status=404)

    async def _handle_webhook(self, request):
        """处理飞书 webhook 回调（事件异步处理，避免飞书等待超时）"""
        try:
            data = await request.json()

            if data.get('type') == 'url_verification':
                challenge = data.get('challenge')
                return web.json_response({'challenge': challenge})

            if self.verification_token and data.get('header', {}).get('token') != self.verification_token:
                return web.Response(status=403)

            msg_type = data.get('header', {}).get('event_type')

            if msg_type == 'im.message.receive_v1':
                asyncio.create_task(self._run_feishu_im_event(data))
            elif msg_type == 'im.message.message_read_v1':
                pass

            return web.Response()

        except Exception as e:
            logger.error(f'Error handling webhook: {e}')
            return web.Response(status=500)

    async def _run_feishu_im_event(self, data: Dict[str, Any]):
        try:
            await self._handle_chat_message(data)
        except Exception as e:
            logger.error(f'Feishu IM event handler error: {e}', exc_info=True)

    async def _handle_test_message(self, request):
        """本地测试接口 - 不需要飞书回调"""
        try:
            data = await request.json()
            user_id = data.get('user_id', 'test_user_001')
            text = data.get('text', '')

            if not text:
                return web.json_response({'error': 'Missing text parameter'}, status=400)

            logger.info(f'Test Message - User: {user_id}, Text: {text}')
            reply = await self._process_message(user_id, text)

            return web.json_response({
                'success': True,
                'reply': reply
            })

        except Exception as e:
            logger.error(f'Error handling test message: {e}')
            return web.json_response({'error': str(e)}, status=500)

    async def _handle_chat_message(self, data: Dict[str, Any]):
        """处理聊天消息"""
        try:
            event = data.get('event', {})
            message = event.get('message', {})
            sender = event.get('sender', {})

            content = message.get('content', '{}')

            content_obj = json.loads(content)
            text = content_obj.get('text', '').strip()

            if not text:
                return

            sender_id = sender.get('sender_id', {}).get('open_id', '')
            sender_type = sender.get('sender_type', '')

            if sender_type != 'user':
                return

            message_id = message.get('message_id') or ''
            msg_key = f"{sender_id}:{message_id}" if message_id else f"{sender_id}:{text}"

            if msg_key in self._seen_messages:
                logger.info(f'Message already processed (key: {msg_key}), skipping')
                return

            self._seen_messages[msg_key] = time.time()
            self._save_seen_messages()

            logger.info(f'Feishu Message - OpenID: {sender_id}, Text: {text[:200]}')
            reply = await self._process_message(sender_id, text)
            if reply:
                await self.send_message(sender_id, reply)

        except Exception as e:
            logger.error(f'Error handling chat message: {e}')

    def _trim_agent_session(self, history: List[Dict[str, str]]):
        if len(history) > _AGENT_SESSION_MAX:
            del history[: len(history) - _AGENT_SESSION_MAX]

    async def _process_message(self, user_id: str, text: str) -> Optional[str]:
        """飞书 Agent：按控制面板的 system_prompt / 模型调用大模型（多轮会话按用户维度保留）。"""
        try:
            t = text.strip()
            if t.lower() == '/reset' or t in ('/清空', '/清除记忆'):
                self._agent_sessions.pop(user_id, None)
                return '已清空本会话的对话记忆。'

            history = self._agent_sessions.setdefault(user_id, [])
            history.append({'role': 'user', 'content': text})
            self._trim_agent_session(history)

            try:
                reply, upstream_err = await self.agent_chat_completion(history)
            except Exception:
                if history and history[-1].get('role') == 'user':
                    history.pop()
                raise

            if upstream_err is not None:
                if history and history[-1].get('role') == 'user':
                    history.pop()
                return reply

            history.append({'role': 'assistant', 'content': reply})
            self._trim_agent_session(history)
            return reply
        except Exception as e:
            logger.error(f'Error processing message: {e}')
            return f'处理消息时出错: {str(e)}'

    async def send_message(self, user_id: str, text: str):
        """发送消息"""
        try:
            token = await self.get_access_token()
            if not token:
                return

            url = "https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=open_id"
            headers = {
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json"
            }
            data = {
                "receive_id": user_id,
                "msg_type": "text",
                "content": json.dumps({"text": text})
            }

            response = requests.post(url, headers=headers, json=data, timeout=10)
            result = response.json()

            if result.get('code') != 0:
                logger.error(f'Failed to send message: {result}')

        except Exception as e:
            logger.error(f'Error sending message: {e}')
