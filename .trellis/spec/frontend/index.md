# Frontend Development Guidelines

> Best practices for frontend development in this project.

---

## Overview

This directory contains guidelines for frontend development. Fill in each file with your project's specific conventions.

---

## Guidelines Index

| Guide | Description | Status |
|-------|-------------|--------|
| [Directory Structure](./directory-structure.md) | Module organization and file layout | Implemented |
| [Component Guidelines](./component-guidelines.md) | Component patterns, props, composition | Implemented |
| [Hook Guidelines](./hook-guidelines.md) | Custom hooks, data fetching patterns | Implemented |
| [State Management](./state-management.md) | Local state, global state, server state | Implemented |
| [Quality Guidelines](./quality-guidelines.md) | Code standards, forbidden patterns | Implemented for M1 MVP |
| [Type Safety](./type-safety.md) | Type patterns, validation | Implemented |
| [持仓详情与止盈交互](./portfolio-detail-guidelines.md) | 图表轮询、批次按价合并与默认升序、交易编辑与刷新、继承与精确百分数、雪球外部跳转 | 已实现 |
| [活动仓位展示与排序](./active-position-dashboard.md) | 持仓成本、当前价值、报价提示、最低价批次与涨幅排序、显示关注与常驻关注标签、非阻塞全局刷新提示、查找股票直接收藏 | 已实现 |
| [移动端高信息密度视图](./mobile-high-density.md) | 768px 分端视口、零横向溢出、紧凑列表与弹窗适配契约 | 已实现 |

---

## How to Fill These Guidelines

For each guideline file:

1. Document your project's **actual conventions** (not ideals)
2. Include **code examples** from your codebase
3. List **forbidden patterns** and why
4. Add **common mistakes** your team has made

The goal is to help AI assistants and new team members understand how YOUR project works.

---

**Language**: All documentation should be written in **English**.
