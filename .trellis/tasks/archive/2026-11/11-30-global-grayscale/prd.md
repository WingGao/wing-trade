# 全局黑白模式

## 目标

为用户提供一键切换全局页面黑白（灰度）显示的功能，通过 CSS 滤镜作用于整个站点界面，便于在需要低视觉干扰或防红绿情绪波动等场景下随时开启与关闭。

## 需求

1. **全局黑白状态与持久化**
   - 在 `frontend/src/stores/preferences.ts` 的 `usePreferencesStore` 中新增 `grayscaleMode` 布尔状态与 `toggleGrayscaleMode` 方法。
   - 默认值为 `false`（彩色模式），通过 `localStorage` 键 `wing-trade:grayscaleMode` 持久化；刷新页面或重新打开站点时自动恢复上次选择。
   - 遵循项目现有持久化容错逻辑，隐私模式或存储受限时安全降级。
2. **全局 CSS 滤镜生效机制**
   - 在 `frontend/src/styles.css` 中定义根元素样式类（如 `html.is-grayscale`），应用 `filter: grayscale(100%)`（兼容 `-webkit-filter: grayscale(100%)`）。
   - 应用启动及状态变更时，同步切换 `document.documentElement` 上的 `is-grayscale` 类名，确保覆盖全站所有路由页面（含登录页）、图表以及 Element Plus 挂载于 `body` 下的弹窗、抽屉、下拉菜单和消息提示。
   - 滤镜必须作用于 `html` 根元素而非 `body` 或 `#app`，避免产生新的包含块导致移动端固定底栏（`.m-tabbar`）或弹窗 `position: fixed` 定位异常。
3. **桌面端与移动端切换入口**
   - **桌面端**（`frontend/src/App.vue` `.topbar-user`）：在顶栏右侧账户操作区旁提供快捷切换按钮，明确反映当前状态（例如“黑白”/“彩色”或激活态高亮，附带 `title`/`aria-pressed` 语义属性）。
   - **移动端**（`frontend/src/App.vue` `.m-topbar-user`）：在顶栏右侧提供紧凑型切换按钮，确保在 `<= 768px` 窄屏下不产生横向溢出，且与账户切换器、`+` 按钮、退出按钮协调排版。

## 验收标准

- [ ] 桌面端点击顶栏黑白模式按钮后，整站页面立即切换为黑白灰度显示，再次点击立即恢复彩色。
- [ ] 移动端（`<= 768px`）顶栏可正常点击切换黑白模式，页面无横向滚动溢出，底部 `.m-tabbar` 固定定位正常。
- [ ] 开启黑白模式时，Element Plus 弹窗、抽屉、下拉选择框、消息提示及图表均同步呈现黑白效果。
- [ ] 刷新页面后，黑白模式开关状态与页面滤镜效果保持上次选择，无首屏状态丢失。
- [ ] 新增或修改的所有方法均有中文注释；前端 `npm run type-check` 与 `npm run build` 均通过。

## 不在范围内

- 后端用户配置持久化与跨设备同步。
- 灰度百分比滑块、暗黑/深色模式主题切换。
- 自定义快捷键绑定。
