# 配置边界

前端路由在 App.tsx，菜单在 Sidebar.tsx。服务端会话和资源归属检查负责访问控制。旧模块状态文件与菜单权限声明已停用。
调度入口见 scripts/jobs/run_scheduler.py 和 scripts/official_crawler_stub.py。核对实际读取配置的调用方后再修改运行规则。
