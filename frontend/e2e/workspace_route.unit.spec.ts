import { expect, test } from '@playwright/test'
import {
  buildWorkspacePath,
  formatDocumentTitle,
  isWorkspaceBusinessPath,
  parseWorkspacePath,
  stripActingPrefix,
  stripWorkspacePrefixes,
} from '../src/utils/workspaceRoute'

test.describe('workspaceRoute 代管与账户路径工具', () => {
  test('isWorkspaceBusinessPath 仅匹配工作台业务子路径', () => {
    expect(isWorkspaceBusinessPath('/dashboard')).toBe(true)
    expect(isWorkspaceBusinessPath('/trades')).toBe(true)
    expect(isWorkspaceBusinessPath('/analytics')).toBe(true)
    expect(isWorkspaceBusinessPath('/security/SH/600519')).toBe(true)
    expect(isWorkspaceBusinessPath('/admin/users')).toBe(false)
    expect(isWorkspaceBusinessPath('/login')).toBe(false)
  })

  test('stripActingPrefix 仅剥离 /u/:userId 前缀并保留账户前缀与普通路径', () => {
    expect(stripActingPrefix('/u/alice-1/dashboard')).toBe('/dashboard')
    expect(stripActingPrefix('/u/alice-1/a/acc-1/trades')).toBe('/a/acc-1/trades')
    expect(stripActingPrefix('/u/alice-1/security/US/AAPL')).toBe('/security/US/AAPL')
    expect(stripActingPrefix('/u/alice-1')).toBe('/dashboard')
    expect(stripActingPrefix('/dashboard')).toBe('/dashboard')
    expect(stripActingPrefix('/admin/users')).toBe('/admin/users')
  })

  test('parseWorkspacePath 与 stripWorkspacePrefixes 正确拆解代管、账户和业务路径', () => {
    expect(parseWorkspacePath('/a/acc-1/dashboard')).toEqual({
      actingUserId: null,
      accountId: 'acc-1',
      businessPath: '/dashboard',
    })
    expect(parseWorkspacePath('/a/acc-1')).toEqual({
      actingUserId: null,
      accountId: 'acc-1',
      businessPath: '/dashboard',
    })
    expect(parseWorkspacePath('/u/user-9/a/acc-2/security/US/AAPL')).toEqual({
      actingUserId: 'user-9',
      accountId: 'acc-2',
      businessPath: '/security/US/AAPL',
    })
    expect(parseWorkspacePath('/u/user-9/a/acc-2')).toEqual({
      actingUserId: 'user-9',
      accountId: 'acc-2',
      businessPath: '/dashboard',
    })
    expect(parseWorkspacePath('/admin/users')).toEqual({
      actingUserId: null,
      accountId: null,
      businessPath: '/admin/users',
    })
    expect(stripWorkspacePrefixes('/u/user-9/a/acc-2/trades')).toBe('/trades')
    expect(stripWorkspacePrefixes('/a/acc-1/analytics')).toBe('/analytics')
  })

  test('buildWorkspacePath 按代管视角与账户 ID 组合规范路径，非业务路径不拼接', () => {
    expect(buildWorkspacePath('/dashboard', 'user-123')).toBe('/u/user-123/dashboard')
    expect(buildWorkspacePath('/dashboard', null, 'acc-1')).toBe('/a/acc-1/dashboard')
    expect(buildWorkspacePath('/security/SH/600519', 'user-123', 'acc-1')).toBe('/u/user-123/a/acc-1/security/SH/600519')
    expect(buildWorkspacePath('/u/old-user/a/old-acc/trades', 'user-123', 'acc-2')).toBe('/u/user-123/a/acc-2/trades')
    expect(buildWorkspacePath('/a/old-acc/analytics', null, 'acc-2')).toBe('/a/acc-2/analytics')
    expect(buildWorkspacePath('/admin/users', 'user-123', 'acc-1')).toBe('/admin/users')
    expect(buildWorkspacePath('/dashboard', null, null)).toBe('/dashboard')
    expect(buildWorkspacePath('/u/user-123/a/acc-1/analytics', '', '')).toBe('/analytics')
  })

  test('formatDocumentTitle 在工作台页面正确拼接代管用户与账户名', () => {
    expect(formatDocumentTitle('总览', { accountName: '美股账户', includeAccount: true }))
      .toBe('[美股账户] 总览 - 交易账本')
    expect(formatDocumentTitle('持仓详情', { actingUserLabel: '张三', accountName: 'A股账户', includeAccount: true }))
      .toBe('[张三 · A股账户] 持仓详情 - 交易账本')
    expect(formatDocumentTitle('总览', { actingUserLabel: '张三', accountName: null, includeAccount: true }))
      .toBe('[张三] 总览 - 交易账本')
    expect(formatDocumentTitle('用户管理', { accountName: '美股账户', includeAccount: false }))
      .toBe('用户管理 - 交易账本')
    expect(formatDocumentTitle('登录')).toBe('登录 - 交易账本')
  })
})
