#!/bin/bash

set -e

PROJECT_NAME="$1"

BASE_DIR="/www/projects"
SCRIPTS_DIR="/www/scripts"

if [ -z "$PROJECT_NAME" ]; then
    echo "ERROR=项目名称不能为空"
    exit 1
fi

PROJECT_DIR="$BASE_DIR/$PROJECT_NAME"

if [ ! -d "$PROJECT_DIR" ]; then
    echo "ERROR=项目 $PROJECT_NAME 不存在"
    exit 1
fi

cd "$PROJECT_DIR"

if [ ! -d ".git" ]; then
    echo "ERROR=项目不是 Git 仓库，无法更新"
    exit 1
fi

echo "拉取最新代码..."
git fetch origin
git reset --hard origin/$(git rev-parse --abbrev-ref HEAD)

if [ $? -ne 0 ]; then
    echo "ERROR=代码更新失败"
    exit 1
fi

echo "重新安装依赖..."
if [ -f "$PROJECT_DIR/package.json" ]; then
    npm install --production

elif [ -f "$PROJECT_DIR/requirements.txt" ]; then
    pip install -r "$PROJECT_DIR/requirements.txt" -q

elif [ -f "$PROJECT_DIR/pyproject.toml" ]; then
    poetry install --no-interaction

elif [ -f "$PROJECT_DIR/composer.json" ]; then
    composer install --no-interaction --optimize-autoloader

else
    echo "未检测到依赖文件，跳过依赖安装"
fi

echo "重启服务..."
pm2 restart "$PROJECT_NAME"

sleep 2

STATUS=$(pm2 jlist | grep -o "\"name\":\"$PROJECT_NAME\"[^\}]*\"status\":\"[^\"]*\"" | grep -o "\"status\":\"[^\"]*\"" | cut -d'"' -f4)

echo "MESSAGE=项目已更新到最新版本"
echo "STATUS=${STATUS:-running}"