#!/bin/bash

set -e

PROJECT_NAME="$1"
GITHUB_URL="$2"
BRANCH="${3:-main}"

BASE_DIR="/www/projects"
SCRIPTS_DIR="/www/scripts"
LOGS_DIR="/www/logs"
PORT_START=3001

if [ -z "$PROJECT_NAME" ]; then
    echo "ERROR=项目名称不能为空"
    exit 1
fi

if [ -z "$GITHUB_URL" ]; then
    echo "ERROR=GitHub 仓库地址不能为空"
    exit 1
fi

PROJECT_DIR="$BASE_DIR/$PROJECT_NAME"

if [ -d "$PROJECT_DIR" ]; then
    echo "ERROR=项目 $PROJECT_NAME 已存在"
    exit 1
fi

mkdir -p "$PROJECT_DIR"
mkdir -p "$LOGS_DIR/nginx"

echo "正在克隆代码..."
git clone -b "$BRANCH" --depth 1 "$GITHUB_URL" "$PROJECT_DIR"

if [ $? -ne 0 ]; then
    echo "ERROR=代码克隆失败"
    rm -rf "$PROJECT_DIR"
    exit 1
fi

echo "检测项目类型..."
if [ -f "$PROJECT_DIR/package.json" ]; then
    echo "检测到 Node.js 项目"
    cd "$PROJECT_DIR"
    npm install --production

    if [ -f "$PROJECT_DIR/.env.example" ]; then
        cp "$PROJECT_DIR/.env.example" "$PROJECT_DIR/.env"
    fi

elif [ -f "$PROJECT_DIR/requirements.txt" ]; then
    echo "检测到 Python 项目"
    pip install -r "$PROJECT_DIR/requirements.txt" -q

    if [ -f "$PROJECT_DIR/.env.example" ]; then
        cp "$PROJECT_DIR/.env.example" "$PROJECT_DIR/.env"
    fi

elif [ -f "$PROJECT_DIR/pyproject.toml" ]; then
    echo "检测到 Poetry 项目"
    cd "$PROJECT_DIR"
    poetry install --no-interaction

elif [ -f "$PROJECT_DIR/composer.json" ]; then
    echo "检测到 PHP 项目"
    cd "$PROJECT_DIR"
    composer install --no-interaction --optimize-autoloader

elif [ -f "$PROJECT_DIR/go.mod" ]; then
    echo "检测到 Go 项目"
    cd "$PROJECT_DIR"
    go build -o "$PROJECT_NAME"

else
    echo "未检测到依赖文件，跳过依赖安装"
fi

echo "分配端口..."
PORT=$PORT_START
while ss -tuln | grep -q ":$PORT "; do
    PORT=$((PORT + 1))
done

export PORT

echo "启动服务..."
if [ -f "$PROJECT_DIR/package.json" ]; then
    cd "$PROJECT_DIR"
    pm2 start npm --name "$PROJECT_NAME" -- start --update-env

elif [ -f "$PROJECT_DIR/requirements.txt" ]; then
    if [ -f "$PROJECT_DIR/app.py" ]; then
        pm2 start python --name "$PROJECT_NAME" -- "$PROJECT_DIR/app.py" --port "$PORT" --update-env
    elif [ -f "$PROJECT_DIR/main.py" ]; then
        pm2 start python --name "$PROJECT_NAME" -- "$PROJECT_DIR/main.py" --port "$PORT" --update-env
    elif [ -f "$PROJECT_DIR/run.py" ]; then
        pm2 start python --name "$PROJECT_NAME" -- "$PROJECT_DIR/run.py" --port "$PORT" --update-env
    else
        echo "ERROR=未找到 Python 入口文件"
        exit 1
    fi

elif [ -f "$PROJECT_DIR/pyproject.toml" ]; then
    cd "$PROJECT_DIR"
    pm2 start poetry --name "$PROJECT_NAME" -- run python main.py --port "$PORT" --update-env

elif [ -f "$PROJECT_DIR/go.mod" ]; then
    pm2 start "$PROJECT_DIR/$PROJECT_NAME" --name "$PROJECT_NAME" --update-env

else
    if [ -f "$PROJECT_DIR/index.js" ]; then
        cd "$PROJECT_DIR"
        pm2 start index.js --name "$PROJECT_NAME" --update-env
    elif [ -f "$PROJECT_DIR/server.js" ]; then
        cd "$PROJECT_DIR"
        pm2 start server.js --name "$PROJECT_NAME" --update-env
    else
        echo "ERROR=未找到可启动的文件"
        exit 1
    fi
fi

sleep 2

echo "创建 Nginx 配置..."
DOMAIN="${PROJECT_NAME}.example.com"

cat > "/etc/nginx/conf.d/${PROJECT_NAME}.conf" << EOF
server {
    listen 80;
    server_name ${DOMAIN};

    client_max_body_size 100M;

    access_log ${LOGS_DIR}/nginx/${PROJECT_NAME}-access.log;
    error_log ${LOGS_DIR}/nginx/${PROJECT_NAME}-error.log;

    location / {
        proxy_pass http://127.0.0.1:${PORT};
        proxy_http_version 1.1;

        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection "upgrade";

        proxy_connect_timeout 60s;
        proxy_send_timeout 60s;
        proxy_read_timeout 60s;

        proxy_buffering off;
        proxy_request_buffering off;
    }

    location /ws {
        proxy_pass http://127.0.0.1:${PORT};
        proxy_http_version 1.1;

        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection "upgrade";

        proxy_read_timeout 86400;
    }
}
EOF

nginx -s reload

sleep 1

echo "PORT=${PORT}"
echo "DOMAIN=${DOMAIN}"
echo "MESSAGE=项目部署成功"