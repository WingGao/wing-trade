import { expect, test } from '@playwright/test'
import {
  buildWorkspacePath,
  isWorkspaceBusinessPath,
  stripActingPrefix,
} from '../src/utils/workspaceRoute'

test.describe('workspaceRoute 管理员代管路径工具', () => {
  test('isWorkspaceBusinessPath 仅匹配工作台业务子路径', () => {
    expect(isWorkspaceBusinessPath('/dashboard')).toBe(true)
    expect(isWorkspaceBusinessPath('/trades')).toBe(true)
    expect(isWorkspaceBusinessPath('/analytics')).toBe(true)
    expect(isWorkspaceBusinessPath('/security/SH/600519')).toBe(true)
    expect(isWorkspaceBusinessPath('/admin/users')).toBe(false)
    expect(isWorkspaceBusinessPath('/login')).toBe(false)
  })

  test('stripActingPrefix 剥离 /u/:userId 前缀并保持普通路径不变', () => {
    expect(stripActingPrefix('/u/alice-1/dashboard')).toBe('/dashboard')
    expect(stripActingPrefix('/u/alice-1/trades')).toBe('/trades')
    expect(stripActingPrefix('/u/alice-1/security/US/AAPL')).toBe('/security/US/AAPL')
    expect(stripActingPrefix('/u/alice-1')).toBe('/dashboard')
    expect(stripActingPrefix('/dashboard')).toBe('/dashboard')
    expect(stripActingPrefix('/admin/users')).toBe('/admin/users')
  })

  test('buildWorkspacePath 在代管态下保留业务路径前缀，非业务路径不拼接', () => {
    expect(buildWorkspacePath('/dashboard', 'user-123')).toBe('/u/user-123/dashboard')
    expect(buildWorkspacePath('/security/SH/600519', 'user-123')).toBe('/u/user-123/security/SH/600519')
    expect(buildWorkspacePath('/u/old-user/trades', 'user-123')).toBe('/u/user-123/trades')
    expect(buildWorkspacePath('/admin/users', 'user-123')).toBe('/admin/users')
    expect(buildWorkspacePath('/dashboard', null)).toBe('/dashboard')
    expect(buildWorkspacePath('/u/user-123/analytics', '')).toBe('/analytics')
  })
})
