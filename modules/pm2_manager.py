import asyncio
import json
import logging
import re
import yaml
from pathlib import Path
from typing import Dict, Any, Optional, List

logger = logging.getLogger(__name__)


class PM2Manager:
    """PM2 管理模块"""

    def __init__(self, config_path: str = None):
        self.config = self._load_config(config_path)
        self.apps_dir = self.config.get('pm2', {}).get('apps_dir', '/www/projects')
        self.max_restarts = self.config.get('pm2', {}).get('max_restarts', 10)
        self.memory_limit = self.config.get('pm2', {}).get('memory_limit', '512M')
        self.port_start = self.config.get('server', {}).get('port_start', 3001)
        self.used_ports: List[int] = []

    def _load_config(self, config_path: Optional[str]) -> Dict[str, Any]:
        """加载配置文件"""
        if config_path is None:
            config_path = Path(__file__).parent.parent / 'config.yaml'

        if Path(config_path).exists():
            with open(config_path, 'r', encoding='utf-8') as f:
                return yaml.safe_load(f)
        return {}

    async def _run_pm2_command(self, *args) -> Dict[str, Any]:
        """运行 PM2 命令"""
        cmd = ['pm2'] + list(args)

        logger.info(f'Running PM2 command: {" ".join(cmd)}')

        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )

        stdout, stderr = await process.communicate()

        stdout_text = stdout.decode('utf-8') if stdout else ''
        stderr_text = stderr.decode('utf-8') if stderr else ''

        if process.returncode != 0 and stderr_text:
            logger.error(f'PM2 command error: {stderr_text}')

        return {
            'returncode': process.returncode,
            'stdout': stdout_text,
            'stderr': stderr_text
        }

    def get_next_available_port(self) -> int:
        """获取下一个可用端口"""
        asyncio.run(self._refresh_used_ports())

        port = self.port_start
        while port in self.used_ports:
            port += 1

        if port > 65535:
            port = self.port_start

        return port

    async def _refresh_used_ports(self):
        """刷新已使用的端口列表"""
        result = await self._run_pm2_command('jlist')

        if result['returncode'] == 0:
            try:
                processes = json.loads(result['stdout'])
                self.used_ports = []
                for proc in processes:
                    if 'env' in proc and 'PORT' in proc['env']:
                        try:
                            port = int(proc['env']['PORT'])
                            self.used_ports.append(port)
                        except (ValueError, TypeError):
                            pass
            except json.JSONDecodeError:
                logger.warning('Failed to parse PM2 jlist output')

    async def start_project(self, project_name: str, project_dir: str, port: int, entry_point: str = None) -> Dict[str, Any]:
        """启动项目"""
        project_path = Path(project_dir)

        if not project_path.exists():
            return {
                'error': True,
                'error_message': f'项目目录不存在: {project_dir}'
            }

        await self._refresh_used_ports()

        start_cmd = self._determine_start_command(project_path, entry_point)

        if not start_cmd:
            return {
                'error': True,
                'error_message': '无法确定启动命令，请提供 package.json 或其他配置文件'
            }

        env = {
            'PORT': str(port),
            'NODE_ENV': 'production'
        }

        name = project_name

        cmd = [
            'pm2', 'start',
            '--name', name,
            '--env', json.dumps(env),
        ]

        if start_cmd['type'] == 'npm':
            cmd.extend(['npm', '--', 'start'])
        elif start_cmd['type'] == 'node':
            cmd.extend(['node', start_cmd['script']])
        elif start_cmd['type'] == 'python':
            cmd.extend(['python', start_cmd['script']])
        else:
            cmd.extend(start_cmd['cmd'])

        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(project_path),
            env={**__import__('os').environ, **env}
        )

        stdout, stderr = await process.communicate()

        stdout_text = stdout.decode('utf-8') if stdout else ''
        stderr_text = stderr.decode('utf-8') if stderr else ''

        logger.info(f'Start output: {stdout_text}')
        if stderr_text:
            logger.warning(f'Start stderr: {stderr_text}')

        if process.returncode != 0:
            return {
                'error': True,
                'error_message': f'启动失败: {stderr_text or stdout_text}'
            }

        await asyncio.sleep(2)

        pm2_result = await self._run_pm2_command('jlist')
        if pm2_result['returncode'] == 0:
            try:
                processes = json.loads(pm2_result['stdout'])
                for proc in processes:
                    if proc.get('name') == name:
                        return {
                            'success': True,
                            'project_name': project_name,
                            'port': port,
                            'pm2_id': proc.get('pm_id'),
                            'status': proc.get('pm2_env', {}).get('status', 'unknown')
                        }
            except json.JSONDecodeError:
                pass

        return {
            'success': True,
            'project_name': project_name,
            'port': port,
            'message': '项目已启动'
        }

    def _determine_start_command(self, project_path: Path, entry_point: str = None) -> Optional[Dict[str, Any]]:
        """确定启动命令"""
        if entry_point:
            ext = Path(entry_point).suffix
            if ext == '.js':
                return {'type': 'node', 'script': entry_point}
            elif ext == '.py':
                return {'type': 'python', 'script': entry_point}

        package_json = project_path / 'package.json'
        if package_json.exists():
            try:
                with open(package_json, 'r', encoding='utf-8') as f:
                    data = json.load(f)

                scripts = data.get('scripts', {})
                if 'start' in scripts:
                    return {'type': 'npm', 'script': 'start'}
                elif 'dev' in scripts:
                    return {'type': 'npm', 'script': 'dev'}

                main = data.get('main')
                if main and (project_path / main).exists():
                    return {'type': 'node', 'script': main}

            except (json.JSONDecodeError, IOError) as e:
                logger.warning(f'Failed to read package.json: {e}')

        requirements_txt = project_path / 'requirements.txt'
        if requirements_txt.exists():
            pyproject = project_path / 'pyproject.toml'
            if pyproject.exists():
                return {'type': 'python', 'script': 'main:app'}
            app_py = project_path / 'app.py'
            if app_py.exists():
                return {'type': 'python', 'script': 'app.py'}
            run_py = project_path / 'run.py'
            if run_py.exists():
                return {'type': 'python', 'script': 'run.py'}

        server_js = project_path / 'server.js'
        if server_js.exists():
            return {'type': 'node', 'script': 'server.js'}

        index_js = project_path / 'index.js'
        if index_js.exists():
            return {'type': 'node', 'script': 'index.js'}

        return None

    async def restart_project(self, project_name: str) -> Dict[str, Any]:
        """重启项目"""
        result = await self._run_pm2_command('restart', project_name)

        if result['returncode'] != 0:
            return {
                'error': True,
                'error_message': f'重启失败: {result["stderr"]}'
            }

        await asyncio.sleep(2)

        status_result = await self.get_status(project_name)
        if status_result.get('error'):
            return status_result

        return {
            'success': True,
            'project_name': project_name,
            'message': '项目已重启',
            'status': status_result.get('status')
        }

    async def stop_project(self, project_name: str) -> Dict[str, Any]:
        """停止项目"""
        result = await self._run_pm2_command('stop', project_name)

        if result['returncode'] != 0:
            return {
                'error': True,
                'error_message': f'停止失败: {result["stderr"]}'
            }

        return {
            'success': True,
            'project_name': project_name,
            'message': '项目已停止'
        }

    async def delete_project(self, project_name: str) -> Dict[str, Any]:
        """删除 PM2 进程"""
        result = await self._run_pm2_command('delete', project_name)

        if result['returncode'] != 0:
            if 'process or namespace' in result['stderr'].lower():
                return {
                    'success': True,
                    'project_name': project_name,
                    'message': '项目不存在于 PM2 中'
                }
            return {
                'error': True,
                'error_message': f'删除失败: {result["stderr"]}'
            }

        return {
            'success': True,
            'project_name': project_name,
            'message': 'PM2 进程已删除'
        }

    async def stop_and_delete(self, project_name: str) -> Dict[str, Any]:
        """停止并删除项目"""
        stop_result = await self.stop_project(project_name)
        if stop_result.get('error') and 'no process' not in str(stop_result.get('error_message', '')).lower():
            pass

        delete_result = await self.delete_project(project_name)
        return delete_result

    async def get_status(self, project_name: str) -> Dict[str, Any]:
        """获取项目状态"""
        result = await self._run_pm2_command('jlist')

        if result['returncode'] != 0:
            return {
                'error': True,
                'error_message': f'获取状态失败: {result["stderr"]}'
            }

        try:
            processes = json.loads(result['stdout'])
            for proc in processes:
                if proc.get('name') == project_name:
                    pm2_env = proc.get('pm2_env', {})
                    monit = proc.get('monit', {})

                    status = pm2_env.get('status', 'unknown')
                    cpu = monit.get('cpu', 0)
                    memory = monit.get('memory', 0)
                    restarts = pm2_env.get('restart_time', 0)
                    uptime = pm2_env.get('pm_uptime', 0)

                    memory_str = self._format_bytes(memory) if memory else '0B'
                    uptime_str = self._format_uptime(uptime) if uptime else 'unknown'

                    return {
                        'success': True,
                        'project_name': project_name,
                        'status': status,
                        'cpu': f'{cpu}%',
                        'memory': memory_str,
                        'uptime': uptime_str,
                        'restarts': restarts,
                        'port': pm2_env.get('PORT', 'unknown')
                    }

            return {
                'error': True,
                'error_message': f'项目 {project_name} 未在 PM2 中运行'
            }

        except json.JSONDecodeError:
            return {
                'error': True,
                'error_message': '解析 PM2 状态失败'
            }

    async def list_all_projects(self) -> List[Dict[str, Any]]:
        """列出所有项目"""
        result = await self._run_pm2_command('jlist')

        if result['returncode'] != 0:
            return []

        try:
            processes = json.loads(result['stdout'])
            projects = []

            for proc in processes:
                pm2_env = proc.get('pm2_env', {})
                projects.append({
                    'name': proc.get('name'),
                    'status': pm2_env.get('status', 'unknown'),
                    'port': pm2_env.get('PORT', 'N/A'),
                    'restarts': pm2_env.get('restart_time', 0)
                })

            return projects

        except json.JSONDecodeError:
            return []

    def get_project_info(self, project_name: str) -> Optional[Dict[str, Any]]:
        """获取项目信息（同步版本）"""
        try:
            result = asyncio.run(self._run_pm2_command('jlist'))

            if result['returncode'] == 0:
                processes = json.loads(result['stdout'])
                for proc in processes:
                    if proc.get('name') == project_name:
                        return {
                            'name': proc.get('name'),
                            'status': proc.get('pm2_env', {}).get('status', 'unknown'),
                            'port': proc.get('pm2_env', {}).get('PORT'),
                        }
        except Exception as e:
            logger.error(f'Failed to get project info: {e}')

        return None

    def _format_bytes(self, bytes_value: int) -> str:
        """格式化字节"""
        if bytes_value < 1024:
            return f'{bytes_value}B'
        elif bytes_value < 1024 * 1024:
            return f'{bytes_value / 1024:.1f}KB'
        elif bytes_value < 1024 * 1024 * 1024:
            return f'{bytes_value / (1024 * 1024):.1f}MB'
        else:
            return f'{bytes_value / (1024 * 1024 * 1024):.1f}GB'

    def _format_uptime(self, timestamp: int) -> str:
        """格式化运行时间"""
        import time
        current_time = int(time.time())
        uptime_seconds = current_time - (timestamp / 1000 if timestamp > 9999999999 else timestamp)

        if uptime_seconds < 60:
            return f'{int(uptime_seconds)}秒'
        elif uptime_seconds < 3600:
            return f'{int(uptime_seconds / 60)}分钟'
        elif uptime_seconds < 86400:
            return f'{int(uptime_seconds / 3600)}小时'
        else:
            return f'{int(uptime_seconds / 86400)}天'