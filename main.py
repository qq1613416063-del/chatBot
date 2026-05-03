#!/usr/bin/env python3

import argparse
import asyncio
import logging
import os
import signal
import sys
import yaml
from pathlib import Path

import colorlog

from modules.feishu_bot import FeishuBot
from modules.qq_bot import QQBot

BASE_DIR = Path(__file__).parent.resolve()
CONFIG_PATH = BASE_DIR / 'config.yaml'


def apply_cli_config_path():
    """
    在启动前解析配置文件路径（不改动则默认使用项目目录下 config.yaml）。
    - 环境变量 BOT_CONFIG：配置文件路径（相对项目目录或绝对路径）
    - 命令行：python main.py -c config.dev.yaml 或 --config /path/to.yaml
    """
    global CONFIG_PATH
    parser = argparse.ArgumentParser(description='QQ / 飞书机器人')
    parser.add_argument(
        '-c', '--config',
        default=os.environ.get('BOT_CONFIG', 'config.yaml'),
        help='配置文件路径；默认同目录 config.yaml。可用环境变量 BOT_CONFIG 覆盖。',
    )
    args, _unknown = parser.parse_known_args()
    p = Path(args.config)
    CONFIG_PATH = p.resolve() if p.is_absolute() else (BASE_DIR / p).resolve()
LOG_DIR = BASE_DIR / 'logs'
LOG_FILE = LOG_DIR / 'bot.log'


def load_config():
    """加载配置文件"""
    if CONFIG_PATH.exists():
        with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
            return yaml.safe_load(f) or {}
    return {}


def setup_logging():
    """配置日志"""
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    log_colors = {
        'DEBUG': 'cyan',
        'INFO': 'green',
        'WARNING': 'yellow',
        'ERROR': 'red',
        'CRITICAL': 'red,bg_white',
    }

    formatter = colorlog.ColoredFormatter(
        '%(log_color)s%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S',
        log_colors=log_colors
    )

    file_formatter = logging.Formatter(
        '%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)

    console_handler = colorlog.StreamHandler()
    console_handler.setFormatter(formatter)
    console_handler.setLevel(logging.INFO)
    root_logger.addHandler(console_handler)

    file_handler = logging.FileHandler(LOG_FILE, encoding='utf-8')
    file_handler.setFormatter(file_formatter)
    file_handler.setLevel(logging.DEBUG)
    root_logger.addHandler(file_handler)

    return root_logger


logger = setup_logging()


class BotApplication:
    """机器人应用（支持 QQ、飞书和钉钉配置管理）"""

    def __init__(self):
        self.qq_bot = None
        self.feishu_bot = None
        self.is_running = False
        self.config = load_config()

    async def initialize(self):
        """初始化应用"""
        logger.info('='*50)
        logger.info('Auto Deploy Bot 初始化中...')
        logger.info('='*50)
        logger.info('配置文件: %s', CONFIG_PATH)
        env_tag = (self.config.get('app') or {}).get('environment')
        if env_tag:
            logger.info('app.environment=%s（仅作标识，请在不同环境使用不同配置文件）', env_tag)

        if not CONFIG_PATH.exists():
            logger.error(f'配置文件不存在: {CONFIG_PATH}')
            sys.exit(1)

        qq_config = self.config.get('qq', {})
        feishu_config = self.config.get('feishu', {})
        dingtalk_config = self.config.get('dingtalk', {})

        if qq_config.get('enabled', False):
            logger.info('QQ 机器人已启用')
            self.qq_bot = QQBot(str(CONFIG_PATH))
            await self.qq_bot.initialize()
            logger.info('QQ 机器人初始化完成')
        else:
            logger.info('QQ 机器人未启用')

        if feishu_config.get('enabled', False):
            logger.info('飞书机器人已启用')
            self.feishu_bot = FeishuBot(str(CONFIG_PATH))
            await self.feishu_bot.initialize()
            logger.info('飞书机器人初始化完成')
        else:
            logger.info('飞书机器人未启用')

        if dingtalk_config.get('enabled', False):
            logger.info('钉钉机器人配置已启用（当前版本通过统一控制台管理配置，消息回调待后续接入）')
        else:
            logger.info('钉钉机器人未启用')

        if not self.qq_bot and not self.feishu_bot and not dingtalk_config.get('enabled', False):
            logger.error('没有启用任何机器人！请在 config.yaml 中启用 QQ、飞书或钉钉机器人')
            sys.exit(1)

    async def start(self):
        """启动应用"""
        try:
            logger.info('正在启动机器人...')

            tasks = []
            if self.qq_bot:
                tasks.append(self.qq_bot.start())
            if self.feishu_bot:
                tasks.append(self.feishu_bot.start())

            self.is_running = True

            if tasks:
                await asyncio.gather(*tasks)
            else:
                while self.is_running:
                    await asyncio.sleep(1)

        except KeyboardInterrupt:
            logger.info('收到中断信号')
        except Exception as e:
            logger.error(f'运行错误: {e}')
            raise
        finally:
            await self.stop()

    async def stop(self):
        """停止应用"""
        logger.info('正在停止机器人...')

        if self.qq_bot:
            await self.qq_bot.stop()
        if self.feishu_bot:
            await self.feishu_bot.stop()

        self.is_running = False
        logger.info('机器人已停止')


def signal_handler(signum, frame):
    """信号处理"""
    logger.info(f'收到信号 {signum}')
    sys.exit(0)


async def main():
    """主函数"""
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    app = BotApplication()

    try:
        await app.initialize()
        await app.start()
    except Exception as e:
        logger.error(f'应用异常退出: {e}')
        sys.exit(1)


if __name__ == '__main__':
    apply_cli_config_path()

    print(r"""
    ╔═══════════════════════════════════════════════════════════╗
    ║                                                           ║
    ║     Auto Deploy Bot  服务器自动部署机器人                 ║
    ║                                                           ║
    ║     支持: QQ 机器人 / 飞书机器人 / 钉钉配置            ║
    ║                                                           ║
    ║     版本: 1.0.0                                          ║
    ║                                                           ║
    ╚═══════════════════════════════════════════════════════════╝
    """)

    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info('程序被用户中断')
    except Exception as e:
        logger.error(f'程序异常退出: {e}')
        sys.exit(1)