module.exports = {
  apps: [{
    name: 'wechat-bot',
    script: 'main.py',
    interpreter: 'python3',
    working_dir: '/www/wechat-deploy',
    env: {
      PYTHONPATH: '/www/wechat-deploy'
    },
    instances: 1,
    autorestart: true,
    watch: false,
    max_memory_restart: '1G',
    log_file: '/www/logs/wechat-bot.log',
    error_file: '/www/logs/wechat-bot-error.log',
    out_file: '/www/logs/wechat-bot-out.log',
    time: true,
    restart_delay: 4000,
    max_restarts: 10,
    min_uptime: '10s'
  }]
};