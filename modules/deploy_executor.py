import asyncio
import logging
import yaml
from typing import Dict, Any, Optional
from pathlib import Path

from .github_deployer import GitHubDeployer
from .pm2_manager import PM2Manager
from .nginx_config import NginxConfig

logger = logging.getLogger(__name__)


class DeployExecutor:
    """执行预定义部署脚本（bash 或内置 Python 实现）"""

    def __init__(self, config_path: str = None):
        self.config = self._load_config(config_path)
        self.scripts_dir = (
            self.config.get('deploy', {}).get('scripts_dir')
            or self.config.get('server', {}).get('scripts_dir', '/www/scripts')
        )

        self.github_deployer = GitHubDeployer(config_path)
        self.pm2_manager = PM2Manager(config_path)
        self.nginx_config = NginxConfig(config_path)

        self.action_scripts = {
            'deploy_project': 'deploy_project.sh',
            'update_project': 'update_project.sh',
            'restart_project': 'restart_project.sh',
            'status_project': 'status_project.sh',
            'delete_project': 'delete_project.sh'
        }

        self.allowed_actions = self.config.get('security', {}).get('allowed_actions', [])

    def _load_config(self, config_path: Optional[str]) -> Dict[str, Any]:
        """加载配置文件"""
        if config_path is None:
            config_path = Path(__file__).parent.parent / 'config.yaml'

        if Path(config_path).exists():
            with open(config_path, 'r', encoding='utf-8') as f:
                return yaml.safe_load(f) or {}
        return {}

    async def execute(self, action: str, project_name: str, **kwargs) -> Dict[str, Any]:
        """执行预定义脚本"""
        logger.info(f'Executing action: {action} for project: {project_name}')

        if action not in self.allowed_actions:
            return {
                'error': True,
                'error_message': f'不允许执行 action: {action}'
            }

        if action not in self.action_scripts:
            return {
                'error': True,
                'error_message': f'未知的 action: {action}'
            }

        script_name = self.action_scripts[action]
        script_path = Path(self.scripts_dir) / script_name

        if not script_path.exists():
            return await self._execute_python_implementation(action, project_name, **kwargs)

        try:
            result = await self._execute_script(script_path, project_name, **kwargs)
            return result
        except Exception as e:
            logger.error(f'Script execution failed: {e}')
            return await self._execute_python_implementation(action, project_name, **kwargs)

    async def _execute_script(self, script_path: Path, project_name: str, **kwargs) -> Dict[str, Any]:
        """执行 shell 脚本"""
        cmd = ['bash', str(script_path), project_name]

        if kwargs.get('github_url'):
            cmd.append(kwargs['github_url'])
        if kwargs.get('branch'):
            cmd.append(kwargs['branch'])

        logger.info(f'Running command: {" ".join(cmd)}')

        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(script_path.parent)
        )

        stdout, stderr = await process.communicate()

        stdout_text = stdout.decode('utf-8') if stdout else ''
        stderr_text = stderr.decode('utf-8') if stderr else ''

        logger.info(f'Script output: {stdout_text}')
        if stderr_text:
            logger.warning(f'Script stderr: {stderr_text}')

        if process.returncode != 0:
            return {
                'error': True,
                'error_message': stderr_text or stdout_text or 'Script execution failed',
                'returncode': process.returncode
            }

        return self._parse_script_output(stdout_text, project_name)

    def _parse_script_output(self, output: str, project_name: str) -> Dict[str, Any]:
        """解析脚本输出"""
        result = {
            'project_name': project_name,
            'success': True
        }

        lines = output.strip().split('\n')
        for line in lines:
            line = line.strip()
            if line.startswith('PORT='):
                result['port'] = line.split('=', 1)[1].strip()
            elif line.startswith('DOMAIN='):
                result['domain'] = line.split('=', 1)[1].strip()
            elif line.startswith('STATUS='):
                result['status'] = line.split('=', 1)[1].strip()
            elif line.startswith('MESSAGE='):
                result['message'] = line.split('=', 1)[1].strip()
            elif line.startswith('ERROR='):
                result['error'] = True
                result['error_message'] = line.split('=', 1)[1].strip()
            elif line.startswith('CPU='):
                result['cpu'] = line.split('=', 1)[1].strip()
            elif line.startswith('MEMORY='):
                result['memory'] = line.split('=', 1)[1].strip()
            elif line.startswith('UPTIME='):
                result['uptime'] = line.split('=', 1)[1].strip()
            elif line.startswith('RESTARTS='):
                result['restarts'] = line.split('=', 1)[1].strip()

        return result

    async def _execute_python_implementation(self, action: str, project_name: str, **kwargs) -> Dict[str, Any]:
        """Python 实现的执行逻辑"""
        logger.info(f'Using Python implementation for {action}')

        if action == 'deploy_project':
            return await self._deploy_project(project_name, **kwargs)
        elif action == 'update_project':
            return await self._update_project(project_name)
        elif action == 'restart_project':
            return await self._restart_project(project_name)
        elif action == 'status_project':
            return await self._status_project(project_name)
        elif action == 'delete_project':
            return await self._delete_project(project_name)
        else:
            return {
                'error': True,
                'error_message': f'未实现的 action: {action}'
            }

    async def _deploy_project(self, project_name: str, **kwargs) -> Dict[str, Any]:
        """部署项目"""
        github_url = kwargs.get('github_url')
        branch = kwargs.get('branch', 'main')

        if not github_url:
            return {
                'error': True,
                'error_message': '部署项目需要提供 GitHub 仓库地址'
            }

        try:
            port = self.pm2_manager.get_next_available_port()

            result = await self.github_deployer.clone_and_setup(
                project_name=project_name,
                github_url=github_url,
                branch=branch,
                port=port
            )

            if result.get('error'):
                return result

            pm2_result = await self.pm2_manager.start_project(
                project_name=project_name,
                project_dir=result['project_dir'],
                port=port
            )

            if pm2_result.get('error'):
                return pm2_result

            nginx_result = await self.nginx_config.create_config(
                project_name=project_name,
                port=port
            )

            if nginx_result.get('error'):
                return nginx_result

            base_dir = self.config.get('server', {}).get('base_dir', '/www/projects')
            project_path = Path(base_dir) / project_name

            return {
                'success': True,
                'project_name': project_name,
                'project_dir': str(project_path),
                'port': str(port),
                'domain': f'{project_name}.{self.config.get("server", {}).get("domain_suffix", "example.com")}',
                'message': f'项目已成功部署到 {project_path}'
            }

        except Exception as e:
            logger.error(f'Deploy failed: {e}')
            import traceback
            traceback.print_exc()
            return {
                'error': True,
                'error_message': f'部署失败: {str(e)}'
            }

    async def _update_project(self, project_name: str, **kwargs) -> Dict[str, Any]:
        """更新项目"""
        try:
            base_dir = self.config.get('server', {}).get('base_dir', '/www/projects')
            project_path = Path(base_dir) / project_name

            if not project_path.exists():
                return {
                    'error': True,
                    'error_message': f'项目 {project_name} 不存在，请先部署'
                }

            github_result = await self.github_deployer.pull_and_update(project_name)
            if github_result.get('error'):
                return github_result

            project_info = self.pm2_manager.get_project_info(project_name)
            if not project_info:
                return {
                    'error': True,
                    'error_message': f'项目 {project_name} 未在 PM2 中运行'
                }

            port = project_info.get('port')
            if port:
                self.github_deployer.install_dependencies(project_path)

            restart_result = await self.pm2_manager.restart_project(project_name)
            if restart_result.get('error'):
                return restart_result

            return {
                'success': True,
                'project_name': project_name,
                'message': '项目已更新到最新版本并重启'
            }

        except Exception as e:
            logger.error(f'Update failed: {e}')
            return {
                'error': True,
                'error_message': f'更新失败: {str(e)}'
            }

    async def _restart_project(self, project_name: str, **kwargs) -> Dict[str, Any]:
        """重启项目"""
        try:
            result = await self.pm2_manager.restart_project(project_name)
            return result

        except Exception as e:
            logger.error(f'Restart failed: {e}')
            return {
                'error': True,
                'error_message': f'重启失败: {str(e)}'
            }

    async def _status_project(self, project_name: str, **kwargs) -> Dict[str, Any]:
        """查看项目状态"""
        try:
            result = await self.pm2_manager.get_status(project_name)
            return result

        except Exception as e:
            logger.error(f'Status check failed: {e}')
            return {
                'error': True,
                'error_message': f'状态查询失败: {str(e)}'
            }

    async def _delete_project(self, project_name: str, **kwargs) -> Dict[str, Any]:
        """删除项目"""
        try:
            base_dir = self.config.get('server', {}).get('base_dir', '/www/projects')
            project_path = Path(base_dir) / project_name

            await self.pm2_manager.stop_and_delete(project_name)

            await self.nginx_config.remove_config(project_name)

            if project_path.exists():
                import shutil
                shutil.rmtree(project_path)

            return {
                'success': True,
                'project_name': project_name,
                'message': f'项目 {project_name} 已完全删除'
            }

        except Exception as e:
            logger.error(f'Delete failed: {e}')
            return {
                'error': True,
                'error_message': f'删除失败: {str(e)}'
            }
