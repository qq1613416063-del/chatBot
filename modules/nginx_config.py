import asyncio
import logging
import re
import yaml
from pathlib import Path
from typing import Dict, Any, Optional

logger = logging.getLogger(__name__)


class NginxConfig:
    """Nginx 配置模块"""

    def __init__(self, config_path: str = None):
        self.config = self._load_config(config_path)
        self.config_dir = self.config.get('nginx', {}).get('config_dir', '/etc/nginx/conf.d')
        self.reload_cmd = self.config.get('nginx', {}).get('reload_cmd', 'nginx -s reload')
        self.domain_suffix = self.config.get('server', {}).get('domain_suffix', 'example.com')

    def _load_config(self, config_path: Optional[str]) -> Dict[str, Any]:
        """加载配置文件"""
        if config_path is None:
            config_path = Path(__file__).parent.parent / 'config.yaml'

        if Path(config_path).exists():
            with open(config_path, 'r', encoding='utf-8') as f:
                return yaml.safe_load(f)
        return {}

    def _sanitize_project_name(self, project_name: str) -> str:
        """清理项目名"""
        sanitized = re.sub(r'[^a-zA-Z0-9-]', '', project_name)
        return sanitized[:32]

    async def create_config(self, project_name: str, port: int, domain: str = None) -> Dict[str, Any]:
        """创建 Nginx 配置"""
        project_name = self._sanitize_project_name(project_name)

        if domain is None:
            domain = f'{project_name}.{self.domain_suffix}'

        config_path = Path(self.config_dir) / f'{project_name}.conf'

        if config_path.exists():
            return {
                'error': True,
                'error_message': f'Nginx 配置已存在: {config_path}'
            }

        config_content = self._generate_config(project_name, domain, port)

        try:
            with open(config_path, 'w', encoding='utf-8') as f:
                f.write(config_content)

            logger.info(f'Created Nginx config: {config_path}')

            reload_result = await self._reload_nginx()
            if reload_result.get('error'):
                return reload_result

            return {
                'success': True,
                'project_name': project_name,
                'domain': domain,
                'config_path': str(config_path),
                'message': f'Nginx 配置已创建并加载'
            }

        except Exception as e:
            logger.error(f'Failed to create Nginx config: {e}')
            if config_path.exists():
                config_path.unlink()
            return {
                'error': True,
                'error_message': f'创建 Nginx 配置失败: {str(e)}'
            }

    def _generate_config(self, project_name: str, domain: str, port: int) -> str:
        """生成 Nginx 配置内容"""
        config = f'''server {{
    listen 80;
    server_name {domain};

    client_max_body_size 100M;

    access_log /www/logs/nginx/{project_name}-access.log;
    error_log /www/logs/nginx/{project_name}-error.log;

    location / {{
        proxy_pass http://127.0.0.1:{port};
        proxy_http_version 1.1;

        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";

        proxy_connect_timeout 60s;
        proxy_send_timeout 60s;
        proxy_read_timeout 60s;

        proxy_buffering off;
        proxy_request_buffering off;
    }}

    location /ws {{
        proxy_pass http://127.0.0.1:{port};
        proxy_http_version 1.1;

        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";

        proxy_read_timeout 86400;
    }}
}}

server {{
    listen 443 ssl http2;
    server_name {domain};

    ssl_certificate /etc/letsencrypt/live/{domain}/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/{domain}/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_ciphers ECDHE-ECDSA-AES128-GCM-SHA256:ECDHE-RSA-AES128-GCM-SHA256:ECDHE-ECDSA-AES256-GCM-SHA384:ECDHE-RSA-AES256-GCM-SHA384;
    ssl_prefer_server_ciphers off;

    client_max_body_size 100M;

    access_log /www/logs/nginx/{project_name}-access.log;
    error_log /www/logs/nginx/{project_name}-error.log;

    location / {{
        proxy_pass http://127.0.0.1:{port};
        proxy_http_version 1.1;

        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";

        proxy_connect_timeout 60s;
        proxy_send_timeout 60s;
        proxy_read_timeout 60s;

        proxy_buffering off;
        proxy_request_buffering off;
    }}

    location /ws {{
        proxy_pass http://127.0.0.1:{port};
        proxy_http_version 1.1;

        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";

        proxy_read_timeout 86400;
    }}
}}
'''
        return config

    async def _reload_nginx(self) -> Dict[str, Any]:
        """重新加载 Nginx"""
        try:
            process = await asyncio.create_subprocess_exec(
                'nginx', '-s', 'reload',
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )

            stdout, stderr = await process.communicate()

            if process.returncode != 0:
                error_msg = stderr.decode('utf-8') if stderr else 'Unknown error'

                test_result = await self._test_config()
                if test_result.get('error'):
                    return {
                        'error': True,
                        'error_message': f'Nginx 配置测试失败: {test_result.get("error_message")}'
                    }

                logger.warning(f'Nginx reload warning: {error_msg}')

            return {'success': True}

        except Exception as e:
            logger.error(f'Nginx reload failed: {e}')
            return {
                'error': True,
                'error_message': f'Nginx 重新加载失败: {str(e)}'
            }

    async def _test_config(self) -> Dict[str, Any]:
        """测试 Nginx 配置"""
        try:
            process = await asyncio.create_subprocess_exec(
                'nginx', '-t',
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )

            stdout, stderr = await process.communicate()

            output = (stdout + stderr).decode('utf-8')

            if process.returncode != 0:
                return {
                    'error': True,
                    'error_message': output
                }

            return {'success': True, 'message': output}

        except Exception as e:
            return {
                'error': True,
                'error_message': f'配置测试失败: {str(e)}'
            }

    async def remove_config(self, project_name: str) -> Dict[str, Any]:
        """删除 Nginx 配置"""
        project_name = self._sanitize_project_name(project_name)
        config_path = Path(self.config_dir) / f'{project_name}.conf'

        if not config_path.exists():
            return {
                'success': True,
                'message': f'Nginx 配置不存在: {config_path}'
            }

        try:
            config_path.unlink()
            logger.info(f'Deleted Nginx config: {config_path}')

            reload_result = await self._reload_nginx()
            if reload_result.get('error'):
                return reload_result

            return {
                'success': True,
                'project_name': project_name,
                'message': 'Nginx 配置已删除'
            }

        except Exception as e:
            logger.error(f'Failed to delete Nginx config: {e}')
            return {
                'error': True,
                'error_message': f'删除 Nginx 配置失败: {str(e)}'
            }

    async def update_config(self, project_name: str, port: int = None, domain: str = None) -> Dict[str, Any]:
        """更新 Nginx 配置"""
        project_name = self._sanitize_project_name(project_name)
        config_path = Path(self.config_dir) / f'{project_name}.conf'

        if not config_path.exists():
            return await self.create_config(project_name, port or 3001, domain)

        if port is None and domain is None:
            return {
                'success': True,
                'message': '没有需要更新的参数'
            }

        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                content = f.read()

            if port is not None:
                content = re.sub(r'proxy_pass http://127\.0\.0\.1:\d+', f'proxy_pass http://127.0.0.1:{port}', content)

            if domain is not None:
                content = re.sub(r'server_name [^;]+;', f'server_name {domain};', content)

            with open(config_path, 'w', encoding='utf-8') as f:
                f.write(content)

            reload_result = await self._reload_nginx()
            if reload_result.get('error'):
                return reload_result

            return {
                'success': True,
                'project_name': project_name,
                'message': 'Nginx 配置已更新'
            }

        except Exception as e:
            logger.error(f'Failed to update Nginx config: {e}')
            return {
                'error': True,
                'error_message': f'更新 Nginx 配置失败: {str(e)}'
            }

    async def get_config(self, project_name: str) -> Optional[str]:
        """获取 Nginx 配置内容"""
        project_name = self._sanitize_project_name(project_name)
        config_path = Path(self.config_dir) / f'{project_name}.conf'

        if not config_path.exists():
            return None

        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                return f.read()
        except Exception as e:
            logger.error(f'Failed to read Nginx config: {e}')
            return None

    async def list_configs(self) -> list:
        """列出所有 Nginx 配置"""
        config_dir = Path(self.config_dir)

        if not config_dir.exists():
            return []

        configs = []
        for config_file in config_dir.glob('*.conf'):
            try:
                with open(config_file, 'r', encoding='utf-8') as f:
                    content = f.read()

                domain_match = re.search(r'server_name\s+([^;]+);', content)
                port_match = re.search(r'proxy_pass\s+http://127\.0\.0\.1:(\d+)', content)

                configs.append({
                    'file': config_file.name,
                    'domain': domain_match.group(1) if domain_match else 'unknown',
                    'port': port_match.group(1) if port_match else 'unknown'
                })
            except Exception as e:
                logger.warning(f'Failed to read config {config_file}: {e}')

        return configs

    def create_ssl_config(self, domain: str, cert_path: str, key_path: str) -> str:
        """创建 SSL 配置片段"""
        return f'''
    ssl_certificate {cert_path};
    ssl_certificate_key {key_path};
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_ciphers ECDHE-ECDSA-AES128-GCM-SHA256:ECDHE-RSA-AES128-GCM-SHA256:ECDHE-ECDSA-AES256-GCM-SHA384:ECDHE-RSA-AES256-GCM-SHA384;
    ssl_prefer_server_ciphers off;
    ssl_session_cache shared:SSL:10m;
    ssl_session_timeout 10m;
'''