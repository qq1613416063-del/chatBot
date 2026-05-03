#!/bin/bash

set -e

PROJECT_NAME="$1"

if [ -z "$PROJECT_NAME" ]; then
    echo "ERROR=项目名称不能为空"
    exit 1
fi

PROJECT_NAME_SANITIZED=$(echo "$PROJECT_NAME" | sed 's/[^a-zA-Z0-9_-]//g')

if [ "$PROJECT_NAME" != "$PROJECT_NAME_SANITIZED" ]; then
    echo "ERROR=项目名称包含非法字符"
    exit 1
fi

BASE_DIR="/www/projects"
PROJECT_DIR="$BASE_DIR/$PROJECT_NAME"

echo "正在删除项目 $PROJECT_NAME..."

echo "停止 PM2 进程..."
pm2 stop "$PROJECT_NAME" 2>/dev/null || true

echo "删除 PM2 进程..."
pm2 delete "$PROJECT_NAME" 2>/dev/null || true

echo "删除 Nginx 配置..."
if [ -f "/etc/nginx/conf.d/${PROJECT_NAME}.conf" ]; then
    rm -f "/etc/nginx/conf.d/${PROJECT_NAME}.conf"
    nginx -s reload 2>/dev/null || true
fi

echo "删除项目文件..."
if [ -d "$PROJECT_DIR" ]; then
    rm -rf "$PROJECT_DIR"
    echo "项目目录已删除: $PROJECT_DIR"
else
    echo "项目目录不存在，跳过删除"
fi

echo "MESSAGE=项目 $PROJECT_NAME 已完全删除"
echo "STATUS=deleted"