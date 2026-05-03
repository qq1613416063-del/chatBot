import re
import json
import yaml
import logging
import asyncio
import aiohttp
from typing import Dict, Any, Optional, Tuple
from pathlib import Path

logger = logging.getLogger(__name__)


class AIParser:
    """AI 任务解析模块 - 将自然语言解析为标准 JSON"""

    ACTION_PATTERNS = {
        'deploy_project': [
            r'部署\s*(?P<project_name>[a-zA-Z0-9][a-zA-Z0-9-_]*)',
            r'部署项目\s*(?P<project_name>[a-zA-Z0-9][a-zA-Z0-9-_]*)',
            r'新建项目\s*(?P<project_name>[a-zA-Z0-9][a-zA-Z0-9-_]*)',
            r'创建项目\s*(?P<project_name>[a-zA-Z0-9][a-zA-Z0-9-_]*)',
            r'上线\s*(?P<project_name>[a-zA-Z0-9][a-zA-Z0-9-_]*)',
        ],
        'update_project': [
            r'更新\s*(?P<project_name>[a-zA-Z0-9][a-zA-Z0-9-_]*)',
            r'升级\s*(?P<project_name>[a-zA-Z0-9][a-zA-Z0-9-_]*)',
            r'刷新\s*(?P<project_name>[a-zA-Z0-9][a-zA-Z0-9-_]*)',
            r'重新部署\s*(?P<project_name>[a-zA-Z0-9][a-zA-Z0-9-_]*)',
        ],
        'restart_project': [
            r'重启\s*(?P<project_name>[a-zA-Z0-9][a-zA-Z0-9-_]*)',
            r'重新启动\s*(?P<project_name>[a-zA-Z0-9][a-zA-Z0-9-_]*)',
            r'reload\s*(?P<project_name>[a-zA-Z0-9][a-zA-Z0-9-_]*)',
        ],
        'status_project': [
            r'(?:查看|看|查询|获取|检查)\s*(?P<project_name>[a-zA-Z0-9][a-zA-Z0-9-_]*)\s*(?:状态|info|信息)?',
            r'(?P<project_name>[a-zA-Z0-9][a-zA-Z0-9-_]*)\s*(?:状态|info|信息)',
            r'状态\s*(?P<project_name>[a-zA-Z0-9][a-zA-Z0-9-_]*)',
        ],
        'delete_project': [
            r'删除\s*(?P<project_name>[a-zA-Z0-9][a-zA-Z0-9-_]*)',
            r'卸载\s*(?P<project_name>[a-zA-Z0-9][a-zA-Z0-9-_]*)',
            r'移除\s*(?P<project_name>[a-zA-Z0-9][a-zA-Z0-9-_]*)',
            r'销毁\s*(?P<project_name>[a-zA-Z0-9][a-zA-Z0-9-_]*)',
        ]
    }

    CONFIRM_PATTERNS = [
        r'^确认\s*删除\s*(?P<project_name>[a-zA-Z0-9][a-zA-Z0-9-_]*)',
        r'^确认\s*(?P<project_name>[a-zA-Z0-9][a-zA-Z0-9-_]*)',
        r'^确认$',
        r'^是$',
        r'^yes$',
        r'^y$',
        r'^好的$',
        r'^ok$',
        r'^同意$',
    ]

    def __init__(self, config_path: str = None):
        self.config = self._load_config(config_path)
        self.allowed_actions = self.config.get('security', {}).get('allowed_actions', [])
        self.risk_levels = self.config.get('risk_levels', {})
        self.project_name_pattern = self.config.get('security', {}).get('project_name_pattern', r'^[a-zA-Z0-9-_]+$')
        self.pending_confirms: Dict[str, Dict[str, Any]] = {}

        ai_cfg = self.config.get('ai', {}) or {}
        self.ai_enabled = ai_cfg.get('enabled', False)
        self.ai_provider = ai_cfg.get('provider', 'openai')
        self.ai_api_key = ai_cfg.get('api_key', '')
        self.ai_model = ai_cfg.get('model', 'gpt-4')
        self.ai_temperature = ai_cfg.get('temperature', 0.7)
        self.ai_max_tokens = ai_cfg.get('max_tokens', 1000)
        self.ai_system_prompt = ai_cfg.get('system_prompt',
            '你是一个服务器部署助手，解析用户命令为结构化JSON。允许动作：deploy_project, update_project, restart_project, status_project, delete_project。返回格式：{"action": "动作名", "project_name": "项目名", "need_confirm": true/false}')

        logger.info(f'AI Config: enabled={self.ai_enabled}, provider={self.ai_provider}, model={self.ai_model}, api_key set={bool(self.ai_api_key)}')

    def _load_config(self, config_path: Optional[str]) -> Dict[str, Any]:
        """加载配置文件"""
        if config_path and Path(config_path).exists():
            with open(config_path, 'r', encoding='utf-8') as f:
                return yaml.safe_load(f)
        return {}

    async def parse(self, message: str, user_id: str = None) -> Dict[str, Any]:
        """解析自然语言消息"""
        message = message.strip()

        if user_id and self._is_confirm_message(message, user_id):
            return self._handle_confirm(message, user_id)

        greeting_patterns = [
            r'^你好',
            r'^hi',
            r'^hello',
            r'^您好',
            r'^嗨',
            r'^hey',
            r'^在吗',
            r'^在么',
            r'^么',
            r'^喂',
        ]
        for pattern in greeting_patterns:
            if re.match(pattern, message, re.IGNORECASE):
                return {
                    'need_confirm': False,
                    'is_greeting': True,
                    'message': '你好！需要部署项目请说"部署 项目名"'
                }

        casual_patterns = [
            (r'天气', '今天天气不错呀！☀️ 需要部署项目请说"部署 项目名"'),
            (r'你是谁|你是什么', '我是一个服务器部署助手，可以帮你一键部署项目！说"部署 项目名"试试吧'),
            (r'有什么用|能做什么', '我可以帮你：\n📦 部署项目\n🔄 更新项目\n⏭️ 重启项目\n📊 查看状态\n🗑️ 删除项目'),
            (r'帮助|help|help', '使用说明：\n📦 部署 项目名\n🔄 更新 项目名\n⏭️ 重启 项目名\n📊 查看 项目名 状态\n🗑️ 删除 项目名'),
        ]
        for pattern, response in casual_patterns:
            if re.search(pattern, message):
                return {
                    'need_confirm': False,
                    'is_greeting': True,
                    'message': response
                }

        if self.ai_enabled and self.ai_api_key and self.ai_api_key != 'your-api-key-here':
            return await self._parse_with_ai(message, user_id)

        for action, patterns in self.ACTION_PATTERNS.items():
            if action not in self.allowed_actions:
                continue

            for pattern in patterns:
                match = re.search(pattern, message, re.IGNORECASE)
                if match:
                    project_name = match.group('project_name').strip()
                    if self._validate_project_name(project_name):
                        return self._create_action_result(action, project_name, message)

        return {
            'need_confirm': False,
            'is_greeting': True,
            'message': '我是一个服务器部署助手。需要部署项目请说"部署 项目名"'
        }

    async def _parse_with_ai(self, message: str, user_id: str = None) -> Dict[str, Any]:
        """使用 AI 大模型解析自然语言"""
        logger.info(f'Calling AI provider: {self.ai_provider}, model: {self.ai_model}')
        try:
            if self.ai_provider == 'openai':
                return await self._call_openai(message, user_id)
            elif self.ai_provider == 'anthropic':
                return await self._call_anthropic(message, user_id)
            elif self.ai_provider == 'openrouter':
                return await self._call_openrouter(message, user_id)
            else:
                logger.warning(f'Unknown AI provider: {self.ai_provider}, falling back to regex')
                return self._parse_with_regex(message, user_id)
        except Exception as e:
            logger.error(f'AI parsing failed: {e}')
            return self._parse_with_regex(message, user_id)

    async def _call_openai(self, message: str, user_id: str = None) -> Dict[str, Any]:
        """调用 OpenAI API"""
        url = "https://api.openai.com/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.ai_api_key}",
            "Content-Type": "application/json"
        }
        data = {
            "model": self.ai_model,
            "temperature": self.ai_temperature,
            "max_tokens": self.ai_max_tokens,
            "messages": [
                {"role": "system", "content": self.ai_system_prompt},
                {"role": "user", "content": message}
            ]
        }

        timeout = aiohttp.ClientTimeout(total=30)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(url, json=data, headers=headers) as response:
                if response.status != 200:
                    error_text = await response.text()
                    logger.error(f'OpenAI API error: {error_text}')
                    return self._parse_with_regex(message, user_id)

                result = await response.json()
                logger.info(f'AI raw response: {result}')
                content = result['choices'][0]['message']['content']
                logger.info(f'AI content: {content}')

                return self._parse_ai_response(content, message, user_id)

    async def _call_anthropic(self, message: str, user_id: str = None) -> Dict[str, Any]:
        """调用 Anthropic Claude API"""
        url = "https://api.anthropic.com/v1/messages"
        headers = {
            "x-api-key": self.ai_api_key,
            "Content-Type": "application/json",
            "anthropic-version": "2023-06-01"
        }
        data = {
            "model": self.ai_model,
            "temperature": self.ai_temperature,
            "max_tokens": self.ai_max_tokens,
            "system": self.ai_system_prompt,
            "messages": [
                {"role": "user", "content": message}
            ]
        }

        timeout = aiohttp.ClientTimeout(total=30)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(url, json=data, headers=headers) as response:
                if response.status != 200:
                    error_text = await response.text()
                    logger.error(f'Anthropic API error: {error_text}')
                    return self._parse_with_regex(message, user_id)

                result = await response.json()
                content = result['content'][0]['text']

                return self._parse_ai_response(content, message, user_id)

    async def _call_openrouter(self, message: str, user_id: str = None) -> Dict[str, Any]:
        """调用 OpenRouter API"""
        url = "https://openrouter.ai/api/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.ai_api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://zj666.fun",
            "X-Title": "Server Deploy Bot"
        }
        data = {
            "model": self.ai_model,
            "temperature": self.ai_temperature,
            "max_tokens": self.ai_max_tokens,
            "messages": [
                {"role": "system", "content": self.ai_system_prompt},
                {"role": "user", "content": message}
            ]
        }

        timeout = aiohttp.ClientTimeout(total=30)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(url, json=data, headers=headers) as response:
                if response.status != 200:
                    error_text = await response.text()
                    logger.error(f'OpenRouter API error: {error_text}')
                    return self._parse_with_regex(message, user_id)

                result = await response.json()
                logger.info(f'OpenRouter raw response: {result}')
                message_obj = result['choices'][0]['message']
                content = message_obj.get('content') or message_obj.get('reasoning', '')
                logger.info(f'OpenRouter content: {content}')

                return self._parse_ai_response(content, message, user_id)

    def _parse_ai_response(self, content: str, original_message: str, user_id: str = None) -> Dict[str, Any]:
        """解析 AI 返回的 JSON 响应"""
        try:
            content = content.strip()

            if not content.startswith('{'):
                if '```json' in content:
                    content = content.split('```json')[1].split('```')[0].strip()
                elif '```' in content:
                    content = content.split('```')[1].split('```')[0].strip()
                elif content.startswith('json\n') or content.startswith('json\n'):
                    lines = content.split('\n')
                    content = '\n'.join(lines[1:]).strip()
                else:
                    return {
                        'need_confirm': False,
                        'is_greeting': True,
                        'message': content
                    }

            if not content.startswith('{'):
                return {
                    'need_confirm': False,
                    'is_greeting': True,
                    'message': content
                }

            json_str = content
            if '```json' in content:
                json_str = content.split('```json')[1].split('```')[0]
            elif '```' in content:
                json_str = content.split('```')[1].split('```')[0]
            else:
                start = content.find('{')
                end = content.rfind('}') + 1
                if start >= 0 and end > start:
                    json_str = content[start:end]
                else:
                    return {
                        'need_confirm': False,
                        'is_greeting': True,
                        'message': content
                    }

            parsed = json.loads(json_str.strip())

            if parsed.get('is_greeting'):
                return {
                    'need_confirm': False,
                    'is_greeting': True,
                    'message': parsed.get('message', '你好！有什么我可以帮你的吗？')
                }

            action = parsed.get('action')
            project_name = parsed.get('project_name', '')

            if not action or (action and action not in self.allowed_actions):
                return {
                    'need_confirm': False,
                    'is_greeting': True,
                    'message': parsed.get('message', '你好！有什么我可以帮你的吗？')
                }

            github_url, branch = self._extract_github_info(original_message)
            parsed['github_url'] = github_url
            parsed['branch'] = branch or parsed.get('branch', 'main')

            risk_level = self._get_risk_level(action)
            parsed['risk_level'] = risk_level

            if risk_level == 'low':
                parsed['need_confirm'] = False
            else:
                parsed['need_confirm'] = True
                parsed['confirm_message'] = self._generate_confirm_message(
                    action, project_name, github_url, parsed['branch']
                )

            return parsed

        except json.JSONDecodeError as e:
            logger.error(f'Failed to parse AI response as JSON: {e}')
            logger.error(f'AI response: {content}')
            return self._parse_with_regex(message, user_id)
        except Exception as e:
            logger.error(f'Error parsing AI response: {e}')
            return self._parse_with_regex(message, user_id)

    def _parse_with_regex(self, message: str, user_id: str = None) -> Dict[str, Any]:
        """使用正则表达式解析（备用方案）"""
        for action, patterns in self.ACTION_PATTERNS.items():
            if action not in self.allowed_actions:
                continue

            for pattern in patterns:
                match = re.search(pattern, message, re.IGNORECASE)
                if match:
                    project_name = match.group('project_name').strip()
                    if self._validate_project_name(project_name):
                        return self._create_action_result(action, project_name, message)

        return {
            'need_confirm': False,
            'error': True,
            'error_message': '抱歉，我暂时无法理解您的命令。\n\n请使用以下格式：\n📦 部署 项目名\n🔄 更新 项目名\n⏭️ 重启 项目名\n📊 查看 项目名 状态\n🗑️ 删除 项目名\n\n例如：部署 myapp'
        }

    def _extract_github_info(self, message: str) -> Tuple[Optional[str], Optional[str]]:
        """从消息中提取 GitHub URL 和分支"""
        github_pattern = r'(https?://github\.com/[^\s]+|git@github\.com:[^\s]+)'
        match = re.search(github_pattern, message, re.IGNORECASE)
        github_url = match.group(1) if match else None

        branch = None
        branch_pattern = r'-b\s+(\S+)|--branch\s+(\S+)|-B\s+(\S+)'
        match = re.search(branch_pattern, message, re.IGNORECASE)
        if match:
            branch = match.group(1) or match.group(2) or match.group(3)

        return github_url, branch

    def _validate_project_name(self, project_name: str) -> bool:
        """验证项目名称是否合法"""
        if not project_name:
            return False
        return bool(re.match(self.project_name_pattern, project_name))

    def _get_risk_level(self, action: str) -> str:
        """获取动作的风险等级"""
        for level, actions in self.risk_levels.items():
            if action in actions:
                return level
        return 'medium'

    def _create_action_result(self, action: str, project_name: str, message: str) -> Dict[str, Any]:
        """创建标准动作结果"""
        github_url, branch = self._extract_github_info(message)

        result = {
            'action': action,
            'project_name': project_name,
            'github_url': github_url,
            'branch': branch or 'main',
            'need_confirm': False
        }

        risk_level = self._get_risk_level(action)
        result['risk_level'] = risk_level

        if risk_level != 'low':
            result['need_confirm'] = True
            result['confirm_message'] = self._generate_confirm_message(
                action, project_name, github_url, result['branch']
            )

        return result

    def _generate_confirm_message(self, action: str, project_name: str,
                                 github_url: Optional[str], branch: str) -> str:
        """生成确认消息"""
        action_desc = {
            'deploy_project': '部署',
            'update_project': '更新',
            'restart_project': '重启',
            'delete_project': '删除'
        }.get(action, action)

        message = f'确认{action_desc}项目 "{project_name}" 吗？\n\n'

        if github_url:
            message += f'📦 GitHub: {github_url}\n'
        if branch:
            message += f'🌿 分支: {branch}\n'

        if action == 'delete_project':
            message += '\n⚠️ 此操作不可逆！'

        return message

    def _is_confirm_message(self, message: str, user_id: str) -> bool:
        """检查是否是确认消息"""
        if user_id not in self.pending_confirms:
            return False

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
            if re.search(pattern, message, re.IGNORECASE):
                return True
        return False

    def _handle_confirm(self, message: str, user_id: str) -> Dict[str, Any]:
        """处理确认消息"""
        if user_id in self.pending_confirms:
            pending = self.pending_confirms[user_id]
            action = pending.get('action')

            if action == 'delete_project':
                confirm_pattern = rf'^确认\s*删除\s*{pending["project_name"]}'
                if not re.search(confirm_pattern, message, re.IGNORECASE):
                    return {
                        'need_confirm': True,
                        'error_message': f'请输入 "确认删除 {pending["project_name"]}" 来确认删除'
                    }

            return {
                'action': action,
                'project_name': pending.get('project_name'),
                'confirmed': True,
                'github_url': pending.get('github_url'),
                'branch': pending.get('branch')
            }

        return {'error': True, 'error_message': '没有待确认的操作'}

    def _get_pending_confirm(self, user_id: str) -> Optional[Dict[str, Any]]:
        """获取用户的待确认操作"""
        return self.pending_confirms.get(user_id)

    def _set_pending_confirm(self, user_id: str, confirm_data: Dict[str, Any]):
        """设置用户的待确认操作"""
        self.pending_confirms[user_id] = confirm_data

    def clear_pending_confirm(self, user_id: str):
        """清除用户的待确认操作"""
        if user_id in self.pending_confirms:
            del self.pending_confirms[user_id]
    
    async def _call_openrouter_direct(self, messages, ai_config):
        """直接调用 OpenRouter API"""
        import aiohttp
        
        model = ai_config.get('model', 'meta-llama/llama-3.3-70b-instruct:free')
        api_key = ai_config.get('api_key', '')
        
        headers = {
            'Authorization': f'Bearer {api_key}',
            'Content-Type': 'application/json'
        }
        
        payload = {
            'model': model,
            'messages': messages
        }
        
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    'https://openrouter.ai/api/v1/chat/completions',
                    headers=headers,
                    json=payload,
                    timeout=120
                ) as response:
                    result = await response.json()
                    if 'choices' in result and len(result['choices']) > 0:
                        return result['choices'][0]['message']['content']
                    return f'请求失败: {result}'
        except Exception as e:
            return f'调用失败: {e}'
    
    async def _call_openai_direct(self, messages, ai_config):
        """直接调用 OpenAI API"""
        import aiohttp
        
        model = ai_config.get('model', 'gpt-3.5-turbo')
        api_key = ai_config.get('api_key', '')
        
        headers = {
            'Authorization': f'Bearer {api_key}',
            'Content-Type': 'application/json'
        }
        
        payload = {
            'model': model,
            'messages': messages
        }
        
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    'https://api.openai.com/v1/chat/completions',
                    headers=headers,
                    json=payload,
                    timeout=120
                ) as response:
                    result = await response.json()
                    if 'choices' in result and len(result['choices']) > 0:
                        return result['choices'][0]['message']['content']
                    return f'请求失败: {result}'
        except Exception as e:
            return f'调用失败: {e}'
    
    async def _call_anthropic_direct(self, messages, ai_config):
        """直接调用 Anthropic API"""
        import aiohttp
        
        model = ai_config.get('model', 'claude-3-haiku')
        api_key = ai_config.get('api_key', '')
        
        headers = {
            'x-api-key': api_key,
            'content-type': 'application/json',
            'anthropic-version': '2023-06-01'
        }
        
        system_msg = messages[0]['content'] if messages and messages[0]['role'] == 'system' else ''
        filtered_messages = [msg for msg in messages if msg['role'] != 'system']
        
        payload = {
            'model': model,
            'max_tokens': 2048,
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
                    timeout=120
                ) as response:
                    result = await response.json()
                    if 'content' in result and len(result['content']) > 0:
                        return result['content'][0]['text']
                    return f'请求失败: {result}'
        except Exception as e:
            return f'调用失败: {e}'
