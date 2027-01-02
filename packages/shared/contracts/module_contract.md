# Module Maintenance Notes

The application uses explicit React routes, FastAPI routers, job entry points and storage consumers. A panel is not an independently discovered plugin, and this file does not define a module registry, module version gate or separate release process.

- Check the existing API, job, storage and frontend consumers before changing a feature.
- Preserve historical predictions, odds, tickets and audit records when changing code; data changes need their own explicit scope.
- Keep authentication and existing purchase or recommendation checks in the backend.
- Verify only the affected behavior and report gaps. See [frontend maintenance](../../../docs/38_前端功能面板与插件化扩展方案.md), [backend boundaries](../../../docs/37_后端模块拆分与接口契约.md) and [repository rules](../../../AGENTS.md).
