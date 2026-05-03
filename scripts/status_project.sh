#!/bin/bash

PROJECT_NAME="$1"

if [ -z "$PROJECT_NAME" ]; then
    echo "ERROR=项目名称不能为空"
    exit 1
fi

PM2_LIST=$(pm2 jlist 2>/dev/null)

if [ -z "$PM2_LIST" ]; then
    echo "ERROR=无法获取 PM2 进程列表"
    exit 1
fi

PROJECT_INFO=$(echo "$PM2_LIST" | python3 -c "
import sys, json

try:
    processes = json.load(sys.stdin)
    for p in processes:
        if p.get('name') == '$PROJECT_NAME':
            env = p.get('pm2_env', {})
            monit = p.get('monit', {})

            status = env.get('status', 'unknown')
            cpu = monit.get('cpu', 0)
            memory = monit.get('memory', 0)
            restarts = env.get('restart_time', 0)
            uptime = env.get('pm_uptime', 0)
            port = env.get('PORT', 'N/A')

            print(f'STATUS={status}')
            print(f'CPU={cpu}%')
            print(f'MEMORY={memory}')
            print(f'RESTARTS={restarts}')
            print(f'UPTIME={uptime}')
            print(f'PORT={port}')
            sys.exit(0)
    print('ERROR=项目不存在')
    sys.exit(1)
except Exception as e:
    print(f'ERROR={e}')
    sys.exit(1)
" 2>&1)

if [ $? -ne 0 ]; then
    echo "ERROR=项目 $PROJECT_NAME 未在 PM2 中运行"
    exit 1
fi

echo "$PROJECT_INFO"

STATUS=$(echo "$PROJECT_INFO" | grep "^STATUS=" | cut -d= -f2)
CPU=$(echo "$PROJECT_INFO" | grep "^CPU=" | cut -d= -f2)
MEMORY=$(echo "$PROJECT_INFO" | grep "^MEMORY=" | cut -d= -f2)
RESTARTS=$(echo "$PROJECT_INFO" | grep "^RESTARTS=" | cut -d= -f2)
UPTIME=$(echo "$PROJECT_INFO" | grep "^UPTIME=" | cut -d= -f2)
PORT=$(echo "$PROJECT_INFO" | grep "^PORT=" | cut -d= -f2)

if [ "$STATUS" = "online" ]; then
    echo "MESSAGE=项目运行正常"
else
    echo "MESSAGE=项目状态异常"
fi