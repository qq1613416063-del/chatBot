#!/bin/bash

set -e

PROJECT_NAME="$1"

if [ -z "$PROJECT_NAME" ]; then
    echo "ERROR=项目名称不能为空"
    exit 1
fi

EXISTING=$(pm2 jlist 2>/dev/null | grep -o "\"name\":\"$PROJECT_NAME\"" | head -1)

if [ -z "$EXISTING" ]; then
    echo "ERROR=项目 $PROJECT_NAME 未在 PM2 中运行"
    exit 1
fi

echo "重启项目 $PROJECT_NAME..."
pm2 restart "$PROJECT_NAME"

sleep 2

STATUS=$(pm2 jlist | grep -o "\"name\":\"$PROJECT_NAME\"[^\}]*\"status\":\"[^\"]*\"" | grep -o "\"status\":\"[^\"]*\"" | cut -d'"' -f4)

if [ "$STATUS" != "online" ]; then
    echo "WARNING=项目状态异常: $STATUS"
fi

echo "MESSAGE=项目已重启"
echo "STATUS=${STATUS:-online}"