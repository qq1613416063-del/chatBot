import asyncio
import json
import logging
import yaml
from typing import Optional, Dict, Any, Callable
from pathlib import Path
import aiohttp
from aiohttp import web

from .ai_parser import AIParser
from .deploy_executor import DeployExecutor

logger = logging.getLogger(__name__)


class QQBot:
    """QQ 机器人模块 - 使用 OneBot 11 协议"""

    def __init__(self, config_path: str = None):
        self.config = self._load_config(config_path)
        self.qq_config = self.config.get('qq', {})

        self.host = self.qq_config.get('ws_host', '127.0.0.1')
        self.port = self.qq_config.get('ws_port', 8080)
        self.access_token = self.qq_config.get('access_token', '')
        self.bot_qq = self.qq_config.get('bot_qq', '')

        self.ai_parser = AIParser(config_path)
        self.executor = DeployExecutor(config_path)

        self.app = None
        self.runner = None
        self.is_running = False

        self._ws_connection = None
        self._message_handlers: Dict[str, Callable] = {}

        self._pending_confirms: Dict[str, Dict[str, Any]] = {}

    def _load_config(self, config_path: Optional[str]) -> Dict[str, Any]:
        """加载配置文件"""
        if config_path is None:
            config_path = Path(__file__).parent.parent / 'config.yaml'

        if Path(config_path).exists():
            with open(config_path, 'r', encoding='utf-8') as f:
                return yaml.safe_load(f)
        return {}

    async def initialize(self):
        """初始化 QQ 机器人"""
        logger.info('Initializing QQ bot...')

        self.app = web.Application()

        self.app.router.add_get('/ws', self._handle_websocket)
        self.app.router.add_post('/ws', self._handle_websocket)

        self.app.router.add_post('/onebot/v11/', self._handle_onebot_api)

        self.app.router.add_get('/health', self._handle_health)

        logger.info(f'QQ bot initialized, listening on {self.host}:{self.port}')

    async def start(self):
        """启动 QQ 机器人"""
        if not self.app:
            await self.initialize()

        self.runner = web.AppRunner(self.app)
        await self.runner.setup()

        site = web.TCPSite(self.runner, self.host, self.port)
        await site.start()

        self.is_running = True
        logger.info(f'QQ bot started on ws://{self.host}:{self.port}')

    async def stop(self):
        """停止 QQ 机器人"""
        logger.info('Stopping QQ bot...')

        if self.runner:
            await self.runner.cleanup()

        self.is_running = False
        logger.info('QQ bot stopped')

    async def _handle_health(self, request):
        """健康检查"""
        return web.json_response({'status': 'ok', 'bot': self.bot_qq})

    async def _handle_websocket(self, request):
        """处理 WebSocket 连接（go-cqhttp/Lagrange）"""
        if self.access_token:
            token = request.headers.get('Authorization', '').replace('Bearer ', '')
            if token != self.access_token:
                return web.Response(status=401, text='Unauthorized')

        ws = web.WebSocketResponse()
        await ws.prepare(request)

        logger.info('WebSocket connection established')

        try:
            async for msg in ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    try:
                        data = json.loads(msg.data)
                        await self._handle_message(ws, data)
                    except json.JSONDecodeError:
                        logger.error(f'Invalid JSON: {msg.data}')
                elif msg.type == aiohttp.WSMsgType.ERROR:
                    logger.error(f'WebSocket error: {ws.exception()}')
        except Exception as e:
            logger.error(f'WebSocket handler error: {e}')

        logger.info('WebSocket connection closed')
        return ws

    async def _handle_message(self, ws, data: Dict[str, Any]):
        """处理接收到的消息"""
        try:
            post_type = data.get('post_type', '')

            if post_type == 'message' or data.get('message_type') == 'group':
                await self._process_message(ws, data)

            elif post_type == 'meta_event':
                if data.get('meta_event_type') == 'heartbeat':
                    pass

        except Exception as e:
            logger.error(f'Error handling message: {e}')
            import traceback
            traceback.print_exc()

    async def _process_message(self, ws, data: Dict[str, Any]):
        """处理消息并生成回复"""
        try:
            user_id = str(data.get('user_id', ''))
            group_id = data.get('group_id')
            message = data.get('message', '')
            raw_message = data.get('raw_message', '')
            message_id = data.get('message_id')
            message_type = data.get('message_type', 'private')

            if isinstance(message, list):
                message = ''.join([
                    m['data']['text'] if isinstance(m, dict) and m.get('type') == 'text' else ''
                    for m in message
                ])

            logger.info(f'QQ Message - User: {user_id}, Group: {group_id}, Message: {message}')

            if message.strip() == '':
                return

            if user_id in self._pending_confirms:
                pending = self._pending_confirms[user_id]

                if self._is_confirm_message(message.strip()):
                    risk_level = self.ai_parser._get_risk_level(pending['action'])

                    if risk_level == 'high' and not self._check_strong_confirm(message, pending['project_name']):
                        reply = f'⚠️ 高风险操作！\n\n确认彻底删除项目 {pending["project_name"]} 吗？\n此操作不可逆！\n\n请回复：确认删除 {pending["project_name"]}'
                        await self._send_message(ws, user_id, group_id, message_type, reply)
                        return

                    result = await self.executor.execute(
                        action=pending['action'],
                        project_name=pending['project_name'],
                        github_url=pending.get('github_url'),
                        branch=pending.get('branch')
                    )

                    del self._pending_confirms[user_id]

                    reply = self._format_result(pending['action'], result)
                    await self._send_message(ws, user_id, group_id, message_type, reply)
                    return
                else:
                    del self._pending_confirms[user_id]
                    reply = '❌ 操作已取消'
                    await self._send_message(ws, user_id, group_id, message_type, reply)
                    return

            parse_result = self.ai_parser.parse(message, user_id)

            if parse_result.get('error'):
                await self._send_message(ws, user_id, group_id, message_type, parse_result.get('error_message'))
                return

            if parse_result.get('need_confirm'):
                self._pending_confirms[user_id] = {
                    'action': parse_result['action'],
                    'project_name': parse_result['project_name'],
                    'github_url': parse_result.get('github_url'),
                    'branch': parse_result.get('branch')
                }
                await self._send_message(ws, user_id, group_id, message_type, parse_result.get('confirm_message'))
                return

            action = parse_result.get('action')
            project_name = parse_result.get('project_name')

            if action and project_name:
                result = await self.executor.execute(
                    action=action,
                    project_name=project_name,
                    github_url=parse_result.get('github_url'),
                    branch=parse_result.get('branch')
                )

                reply = self._format_result(action, result)
                await self._send_message(ws, user_id, group_id, message_type, reply)

        except Exception as e:
            logger.error(f'Error processing message: {e}')
            import traceback
            traceback.print_exc()
            await self._send_message(ws, user_id, group_id, message_type, f'处理消息时出错: {str(e)}')

    def _is_confirm_message(self, message: str) -> bool:
        """检查是否是确认消息"""
        confirm_patterns = [
            r'^确认$',
            r'^是$',
            r'^yes$',
            r'^y$',
            r'^好的$',
            r'^ok$',
            r'^同意$',
        ]
        for pattern in confirm_patterns:
            import re
            if re.search(pattern, message, re.IGNORECASE):
                return True
        return False

    def _check_strong_confirm(self, message: str, project_name: str) -> bool:
        """强确认检查"""
        import re
        pattern = rf'^确认\s*删除\s*{project_name}'
        return bool(re.search(pattern, message, re.IGNORECASE))

    async def _send_message(self, ws, user_id: str, group_id: int, message_type: str, text: str):
        """发送消息"""
        try:
            if message_type == 'group' and group_id:
                msg_data = {
                    'action': 'send_group_msg',
                    'params': {
                        'group_id': group_id,
                        'message': text
                    }
                }
            else:
                msg_data = {
                    'action': 'send_private_msg',
                    'params': {
                        'user_id': int(user_id),
                        'message': text
                    }
                }

            await ws.send_json(msg_data)

        except Exception as e:
            logger.error(f'Error sending message: {e}')

    async def _handle_onebot_api(self, request):
        """处理 OneBot API 请求"""
        if self.access_token:
            token = request.headers.get('X-Access-Token', '')
            if token != self.access_token:
                return web.json_response({'retcode': 401, 'status': 'failed'})

        try:
            data = await request.json()
            action = data.get('action', '')
            params = data.get('params', {})

            logger.info(f'OneBot API: {action}')

            response = {
                'status': 'ok',
                'retcode': 0,
                'data': {}
            }

            if action == 'send_private_msg':
                response['data'] = {'message_id': 0}

            elif action == 'send_group_msg':
                response['data'] = {'message_id': 0}

            elif action == 'get_login_info':
                response['data'] = {
                    'user_id': int(self.bot_qq) if self.bot_qq else 0,
                    'nickname': 'QQ Bot'
                }

            elif action == 'get_group_list':
                response['data'] = []

            elif action == 'get_group_member_list':
                response['data'] = []

            else:
                response['status'] = 'failed'
                response['retcode'] = 100

            return web.json_response(response)

        except Exception as e:
            logger.error(f'OneBot API error: {e}')
            return web.json_response({'status': 'failed', 'retcode': 500})

    def _format_result(self, action: str, result: Dict[str, Any]) -> str:
        """格式化执行结果"""
        if result.get('error'):
            return f'❌ 操作失败\n\n错误: {result.get("error_message")}'

        project_name = result.get('project_name', '')
        domain = result.get('domain', '')
        port = result.get('port', '')

        action_desc = {
            'deploy_project': '部署成功',
            'update_project': '更新成功',
            'restart_project': '重启成功',
            'status_project': '状态查询结果',
            'delete_project': '删除成功'
        }.get(action, '操作完成')

        message = f'✅ {action_desc}！\n\n'

        if action == 'status_project':
            status = result.get('status', 'unknown')
            cpu = result.get('cpu', '0')
            memory = result.get('memory', '0')
            uptime = result.get('uptime', 'unknown')
            restarts = result.get('restarts', 0)

            status_emoji = '🟢' if status == 'online' else '🔴'
            message += f'{status_emoji} 项目: {project_name}\n'
            message += f'📊 状态: {status}\n'
            message += f'💻 CPU: {cpu}\n'
            message += f'🧠 内存: {memory}\n'
            message += f'⏱️ 运行时间: {uptime}\n'
            message += f'🔄 重启次数: {restarts}\n'

            if domain:
                message += f'\n🌐 访问地址: https://{domain}'

        else:
            if domain:
                message += f'🌐 访问地址: https://{domain}\n'
            if port:
                message += f'🔌 端口: {port}\n'
            if result.get('message'):
                message += f'\n📝 {result.get("message")}'

        return message

    def register_handler(self, event: str, handler: Callable):
        """注册消息处理器"""
        self._message_handlers[event] = handler


class QQBotRunner:
    """QQ 机器人运行器"""

    def __init__(self, config_path: str = None):
        self.bot = QQBot(config_path)

    async def run(self):
        """运行机器人"""
        await self.bot.start()

        try:
            while self.bot.is_running:
                await asyncio.sleep(1)
        except KeyboardInterrupt:
            logger.info('Received interrupt signal')
        finally:
            await self.bot.stop()

    def run_sync(self):
        """同步运行机器人"""
        try:
            asyncio.run(self.run())
        except Exception as e:
            logger.error(f'Error running bot: {e}')
            raise