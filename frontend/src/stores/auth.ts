import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { api, setActingUserId } from '../api/client'
import type { AuthUser, RequestCodeRead } from '../api/types'

/** 管理当前登录用户、管理员代管视角及登录/退出状态。 */
export const useAuthStore = defineStore('auth', () => {
  const user = ref<AuthUser | null>(null)
  const actingUser = ref<AuthUser | null>(null)
  const initialized = ref(false)
  const contextReady = ref(false)
  const loading = ref(false)

  const isAuthenticated = computed(() => user.value !== null)
  const isAdmin = computed(() => user.value?.role === 'ADMIN')
  const isActingAs = computed(() => actingUser.value !== null)
  const effectiveUserId = computed(() => actingUser.value?.id ?? user.value?.id ?? '')

  /** 应用启动或首次路由守卫时探测服务端会话状态。 */
  async function init(): Promise<void> {
    if (initialized.value) return
    loading.value = true
    try {
      const response = await api.me()
      user.value = response.user
    } catch {
      user.value = null
    } finally {
      initialized.value = true
      loading.value = false
    }
  }

  /** 请求发送邮箱登录验证码。 */
  async function requestCode(email: string): Promise<RequestCodeRead> {
    return api.requestLoginCode(email)
  }

  /** 提交邮箱与验证码完成登录。 */
  async function verifyCode(email: string, code: string): Promise<AuthUser> {
    const response = await api.verifyLoginCode(email, code)
    user.value = response.user
    initialized.value = true
    return response.user
  }

  /** 校验并进入指定目标用户的管理员代管视角（仅允许 ACTIVE 或 DISABLED 的非本人用户）。 */
  async function enterActingUser(targetUserId: string): Promise<AuthUser> {
    const normalized = targetUserId.trim()
    if (actingUser.value?.id === normalized) {
      setActingUserId(normalized)
      return actingUser.value
    }
    const target = await api.adminUser(normalized)
    if (target.status === 'INVITED') {
      throw new Error('待激活用户尚未初始化账户，无法进入访问')
    }
    actingUser.value = target
    setActingUserId(target.id)
    return target
  }

  /** 退出管理员代管视角，恢复为当前登录用户自身上下文。 */
  function clearActingUser(): void {
    actingUser.value = null
    setActingUserId(null)
  }

  /** 标记当前路由对应的有效用户上下文是否已解析完成，避免首屏加载竞态。 */
  function setContextReady(ready: boolean): void {
    contextReady.value = ready
  }

  /** 主动退出登录并清理本地认证与代管状态。 */
  async function logout(): Promise<void> {
    try {
      await api.logout()
    } finally {
      clearActingUser()
      user.value = null
      initialized.value = true
      contextReady.value = true
    }
  }

  /** 在收到 401 时立即清空前端用户态与代管状态。 */
  function clearAuth(): void {
    clearActingUser()
    user.value = null
    initialized.value = true
    contextReady.value = true
  }

  return {
    user,
    actingUser,
    initialized,
    contextReady,
    loading,
    isAuthenticated,
    isAdmin,
    isActingAs,
    effectiveUserId,
    init,
    requestCode,
    verifyCode,
    enterActingUser,
    clearActingUser,
    setContextReady,
    logout,
    clearAuth,
  }
})
