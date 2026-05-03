import asyncio
import logging
import re
import shutil
import yaml
from pathlib import Path
from typing import Dict, Any, Optional

try:
    import git
    GIT_AVAILABLE = True
except ImportError:
    GIT_AVAILABLE = False

logger = logging.getLogger(__name__)


class GitHubDeployer:
    """GitHub 自动部署模块"""

    def __init__(self, config_path: str = None):
        self.config = self._load_config(config_path)
        self.base_dir = self.config.get('server', {}).get('base_dir', '/www/projects')
        self.timeout = self.config.get('github', {}).get('timeout', 300)
        self.allowed_domains = self.config.get('github', {}).get('allowed_domains', ['github.com', 'gitlab.com'])

        Path(self.base_dir).mkdir(parents=True, exist_ok=True)

    def _load_config(self, config_path: Optional[str]) -> Dict[str, Any]:
        """加载配置文件"""
        if config_path is None:
            config_path = Path(__file__).parent.parent / 'config.yaml'

        if Path(config_path).exists():
            with open(config_path, 'r', encoding='utf-8') as f:
                return yaml.safe_load(f)
        return {}

    def _validate_github_url(self, url: str) -> bool:
        """验证 GitHub URL 合法性"""
        if not url:
            return False

        for domain in self.allowed_domains:
            if domain in url:
                return True

        return False

    def _sanitize_project_name(self, project_name: str) -> str:
        """清理项目名"""
        sanitized = re.sub(r'[^a-zA-Z0-9-_]', '', project_name)
        return sanitized[:32]

    async def clone_and_setup(self, project_name: str, github_url: str, branch: str = 'main', port: int = None) -> Dict[str, Any]:
        """克隆仓库并设置项目"""
        if not self._validate_github_url(github_url):
            return {
                'error': True,
                'error_message': f'不支持的 Git 仓库地址: {github_url}'
            }

        project_name = self._sanitize_project_name(project_name)
        project_path = Path(self.base_dir) / project_name

        if project_path.exists():
            return {
                'error': True,
                'error_message': f'项目 {project_name} 已存在，请先删除或使用更新命令'
            }

        try:
            logger.info(f'Cloning {github_url} (branch: {branch}) to {project_path}')

            if GIT_AVAILABLE:
                result = await self._git_clone(github_url, branch, project_path)
            else:
                result = await self._fallback_git_clone(github_url, branch, project_path)

            if result.get('error'):
                return result

            logger.info(f'Installing dependencies for {project_name}')
            deps_result = self.install_dependencies(project_path)
            if deps_result.get('error'):
                logger.warning(f'Dependency installation had issues: {deps_result.get("error_message")}')

            return {
                'success': True,
                'project_name': project_name,
                'project_dir': str(project_path),
                'github_url': github_url,
                'branch': branch,
                'port': port
            }

        except Exception as e:
            logger.error(f'Clone and setup failed: {e}')
            if project_path.exists():
                shutil.rmtree(project_path, ignore_errors=True)
            return {
                'error': True,
                'error_message': f'克隆失败: {str(e)}'
            }

    async def _git_clone(self, github_url: str, branch: str, project_path: Path) -> Dict[str, Any]:
        """使用 GitPython 克隆"""
        try:
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(
                None,
                lambda: git.Repo.clone_from(
                    github_url,
                    project_path,
                    branch=branch,
                    depth=1
                )
            )
            return {'success': True}
        except git.GitCommandError as e:
            logger.error(f'Git clone error: {e}')
            return {
                'error': True,
                'error_message': f'Git 克隆失败: {str(e)}'
            }

    async def _fallback_git_clone(self, github_url: str, branch: str, project_path: Path) -> Dict[str, Any]:
        """回退到命令行 git"""
        cmd = ['git', 'clone', '-b', branch, '--depth', '1', github_url, str(project_path)]

        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )

        stdout, stderr = await process.communicate()

        if process.returncode != 0:
            error_msg = stderr.decode('utf-8') if stderr else stdout.decode('utf-8')
            return {
                'error': True,
                'error_message': f'Git 克隆失败: {error_msg}'
            }

        return {'success': True}

    def install_dependencies(self, project_path: Path) -> Dict[str, Any]:
        """安装项目依赖"""
        project_path = Path(project_path)

        if not project_path.exists():
            return {
                'error': True,
                'error_message': '项目目录不存在'
            }

        package_json = project_path / 'package.json'
        requirements_txt = project_path / 'requirements.txt'
        pyproject_toml = project_path / 'pyproject.toml'
        composer_json = project_path / 'composer.json'

        if package_json.exists():
            return self._install_npm_dependencies(project_path)
        elif requirements_txt.exists():
            return self._install_pip_dependencies(project_path)
        elif pyproject_toml.exists():
            return self._install_python_poetry(project_path)
        elif composer_json.exists():
            return self._install_composer_dependencies(project_path)
        else:
            return {
                'success': True,
                'message': '未检测到依赖文件，跳过依赖安装'
            }

    def _install_npm_dependencies(self, project_path: Path) -> Dict[str, Any]:
        """安装 npm 依赖"""
        try:
            logger.info(f'Running npm install in {project_path}')

            proc = asyncio.run(
                asyncio.create_subprocess_exec(
                    'npm', 'install',
                    cwd=str(project_path),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE
                )
            )

            return {'success': True, 'message': 'npm 依赖安装完成'}

        except Exception as e:
            logger.error(f'npm install failed: {e}')
            return {
                'error': True,
                'error_message': f'npm 依赖安装失败: {str(e)}'
            }

    def _install_pip_dependencies(self, project_path: Path) -> Dict[str, Any]:
        """安装 pip 依赖"""
        try:
            logger.info(f'Running pip install in {project_path}')

            requirements_file = project_path / 'requirements.txt'

            proc = asyncio.run(
                asyncio.create_subprocess_exec(
                    'pip', 'install', '-r', str(requirements_file),
                    cwd=str(project_path),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE
                )
            )

            return {'success': True, 'message': 'pip 依赖安装完成'}

        except Exception as e:
            logger.error(f'pip install failed: {e}')
            return {
                'error': True,
                'error_message': f'pip 依赖安装失败: {str(e)}'
            }

    def _install_python_poetry(self, project_path: Path) -> Dict[str, Any]:
        """安装 Poetry 依赖"""
        try:
            logger.info(f'Running poetry install in {project_path}')

            proc = asyncio.run(
                asyncio.create_subprocess_exec(
                    'poetry', 'install',
                    cwd=str(project_path),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE
                )
            )

            return {'success': True, 'message': 'Poetry 依赖安装完成'}

        except Exception as e:
            logger.error(f'poetry install failed: {e}')
            return {
                'error': True,
                'error_message': f'Poetry 依赖安装失败: {str(e)}'
            }

    def _install_composer_dependencies(self, project_path: Path) -> Dict[str, Any]:
        """安装 Composer 依赖"""
        try:
            logger.info(f'Running composer install in {project_path}')

            proc = asyncio.run(
                asyncio.create_subprocess_exec(
                    'composer', 'install',
                    cwd=str(project_path),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE
                )
            )

            return {'success': True, 'message': 'Composer 依赖安装完成'}

        except Exception as e:
            logger.error(f'composer install failed: {e}')
            return {
                'error': True,
                'error_message': f'Composer 依赖安装失败: {str(e)}'
            }

    async def pull_and_update(self, project_name: str) -> Dict[str, Any]:
        """拉取更新"""
        project_name = self._sanitize_project_name(project_name)
        project_path = Path(self.base_dir) / project_name

        if not project_path.exists():
            return {
                'error': True,
                'error_message': f'项目 {project_name} 不存在'
            }

        if not GIT_AVAILABLE:
            return await self._fallback_git_pull(project_path)

        try:
            repo = git.Repo(project_path)

            if repo.bare:
                return {
                    'error': True,
                    'error_message': '项目不是 Git 仓库'
                }

            origin = repo.remotes.origin
            origin.pull()

            return {
                'success': True,
                'message': '代码已更新'
            }

        except git.GitCommandError as e:
            logger.error(f'Git pull error: {e}')
            return {
                'error': True,
                'error_message': f'代码更新失败: {str(e)}'
            }
        except Exception as e:
            logger.error(f'Update error: {e}')
            return {
                'error': True,
                'error_message': f'更新失败: {str(e)}'
            }

    async def _fallback_git_pull(self, project_path: Path) -> Dict[str, Any]:
        """回退到命令行 git pull"""
        cmd = ['git', 'pull']

        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(project_path)
        )

        stdout, stderr = await process.communicate()

        if process.returncode != 0:
            error_msg = stderr.decode('utf-8') if stderr else stdout.decode('utf-8')
            return {
                'error': True,
                'error_message': f'Git pull 失败: {error_msg}'
            }

        return {'success': True, 'message': '代码已更新'}

    def detect_project_type(self, project_path: Path) -> str:
        """检测项目类型"""
        package_json = project_path / 'package.json'
        requirements_txt = project_path / 'requirements.txt'
        pyproject_toml = project_path / 'pyproject.toml'
        go_mod = project_path / 'go.mod'
        cargo_toml = project_path / 'Cargo.toml'

        if package_json.exists():
            return 'nodejs'
        elif requirements_txt.exists() or pyproject_toml.exists():
            return 'python'
        elif go_mod.exists():
            return 'go'
        elif cargo_toml.exists():
            return 'rust'
        else:
            return 'unknown'

    def get_package_manager(self, project_path: Path) -> Optional[str]:
        """获取包管理器"""
        package_json = project_path / 'package.json'

        if package_json.exists():
            with open(package_json, 'r', encoding='utf-8') as f:
                data = json.load(f) if 'json' in dir() else {}

            if 'dependencies' in data or 'devDependencies' in data:
                if 'npm' in str(data):
                    return 'npm'
                elif 'yarn' in str(data):
                    return 'yarn'
                elif 'pnpm' in str(data):
                    return 'pnpm'

        requirements_txt = project_path / 'requirements.txt'
        if requirements_txt.exists():
            return 'pip'

        pyproject_toml = project_path / 'pyproject.toml'
        if pyproject_toml.exists():
            return 'poetry'

        return None