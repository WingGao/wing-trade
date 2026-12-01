<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import type { Account, FeeChargeSide } from '../api/types'
import { useAccountsStore } from '../stores/accounts'
import {
  accountToFeeForm,
  DEFAULT_CN_ACCOUNT_FEE_FORM,
  FEE_CHARGE_SIDE_OPTIONS,
  isValidMinFeeInput,
  isValidWanInput,
  wanToRateString,
} from '../utils/accountFees'
import { useViewport } from '../utils/viewport'

const props = defineProps<{ account: Account | null }>()
const emit = defineEmits<{ updated: [account: Account] }>()
const visible = defineModel<boolean>({ default: false })
const accountsStore = useAccountsStore()
const { isMobile } = useViewport()
const saving = ref(false)

const form = reactive<{
  name: string
  broker: string
  commissionWan: string
  commissionMin: string
  commissionSide: FeeChargeSide
  stampDutyWan: string
  stampDutySide: FeeChargeSide
}>({
  name: '',
  broker: '',
  ...DEFAULT_CN_ACCOUNT_FEE_FORM,
})

const isCNY = computed(() => props.account?.currency === 'CNY')

/** 打开弹窗时将当前账户信息与费率配置同步到表单。 */
function syncFormFromAccount(): void {
  const acc = props.account
  if (!acc) return
  form.name = acc.name
  form.broker = acc.broker ?? ''
  const fees = accountToFeeForm(acc)
  form.commissionWan = fees.commissionWan
  form.commissionMin = fees.commissionMin
  form.commissionSide = fees.commissionSide
  form.stampDutyWan = fees.stampDutyWan
  form.stampDutySide = fees.stampDutySide
}

watch(visible, (open) => {
  if (open) syncFormFromAccount()
})

/** 将 A 股费率快捷填充为常见默认配置（万 2 最低 5 元双向 + 印花税万 5 仅卖）。 */
function applyCommonCnDefaults(): void {
  form.commissionWan = DEFAULT_CN_ACCOUNT_FEE_FORM.commissionWan
  form.commissionMin = DEFAULT_CN_ACCOUNT_FEE_FORM.commissionMin
  form.commissionSide = DEFAULT_CN_ACCOUNT_FEE_FORM.commissionSide
  form.stampDutyWan = DEFAULT_CN_ACCOUNT_FEE_FORM.stampDutyWan
  form.stampDutySide = DEFAULT_CN_ACCOUNT_FEE_FORM.stampDutySide
}

/** 校验并保存当前资金账户的编辑结果。 */
async function submit(): Promise<void> {
  const acc = props.account
  if (!acc) return
  if (!form.name.trim()) {
    ElMessage.warning('请输入账户名称')
    return
  }
  if (isCNY.value) {
    if (!isValidWanInput(form.commissionWan)) {
      ElMessage.warning('佣金费率请输入 0 到 10000 之间的非负数字（单位：万分之）')
      return
    }
    if (!isValidMinFeeInput(form.commissionMin)) {
      ElMessage.warning('最低佣金请输入非负数字（0 表示免五）')
      return
    }
    if (!isValidWanInput(form.stampDutyWan)) {
      ElMessage.warning('印花税率请输入 0 到 10000 之间的非负数字（单位：万分之）')
      return
    }
  }
  saving.value = true
  try {
    const updated = await accountsStore.updateAccount(acc.id, {
      name: form.name,
      broker: form.broker.trim() || null,
      ...(isCNY.value
        ? {
            commissionRate: wanToRateString(form.commissionWan),
            commissionMin: form.commissionMin.trim() || '0',
            commissionSide: form.commissionSide,
            stampDutyRate: wanToRateString(form.stampDutyWan),
            stampDutySide: form.stampDutySide,
          }
        : {}),
    })
    ElMessage.success(`已保存账户「${updated.name}」配置`)
    visible.value = false
    emit('updated', updated)
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '保存账户配置失败')
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <el-dialog v-model="visible" title="账户设置与费率" :width="isMobile ? '94vw' : '460px'">
    <el-form v-if="account" :label-position="isMobile ? 'top' : 'right'" :label-width="isMobile ? undefined : '92px'">
      <el-form-item label="结算币种">
        <el-tag :type="isCNY ? 'danger' : 'primary'" effect="plain">
          {{ isCNY ? 'CNY 人民币（A股/基金）' : 'USD 美元（美股）' }}
        </el-tag>
      </el-form-item>
      <el-form-item label="账户名称">
        <el-input v-model="form.name" maxlength="64" placeholder="例如：招商证券 / 盈透美股" />
      </el-form-item>
      <el-form-item label="券商（选填）">
        <el-input v-model="form.broker" maxlength="64" placeholder="例如：华泰 / 招商 / IBKR" />
      </el-form-item>

      <template v-if="isCNY">
        <el-divider content-position="left">
          <span>A 股默认交易费率</span>
        </el-divider>
        <div class="fee-preset-row">
          <span class="fee-preset-tip">仅影响后续新录入的 A 股交易，不修改历史成交</span>
          <el-button type="primary" link size="small" @click="applyCommonCnDefaults">填入常用默认（万2/5元/万5）</el-button>
        </div>
        <el-form-item label="佣金费率">
          <el-input v-model="form.commissionWan" inputmode="decimal" placeholder="如 2 表示万2">
            <template #prepend>万分之</template>
          </el-input>
          <div class="fee-hint">填 2 表示万 2（0.02%），填 0 表示不自动计算佣金</div>
        </el-form-item>
        <el-form-item label="最低佣金">
          <el-input v-model="form.commissionMin" inputmode="decimal" placeholder="如 5，0 表示免五">
            <template #append>元</template>
          </el-input>
        </el-form-item>
        <el-form-item label="佣金方向">
          <el-radio-group v-model="form.commissionSide" size="small">
            <el-radio-button
              v-for="opt in FEE_CHARGE_SIDE_OPTIONS"
              :key="opt.value"
              :value="opt.value"
            >
              {{ opt.label }}
            </el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="印花税率">
          <el-input v-model="form.stampDutyWan" inputmode="decimal" placeholder="如 5 表示万5">
            <template #prepend>万分之</template>
          </el-input>
          <div class="fee-hint">A 股现行标准为卖出单向万 5（0.05%），场外基金不自动套用</div>
        </el-form-item>
        <el-form-item label="印花税方向">
          <el-radio-group v-model="form.stampDutySide" size="small">
            <el-radio-button
              v-for="opt in FEE_CHARGE_SIDE_OPTIONS"
              :key="opt.value"
              :value="opt.value"
            >
              {{ opt.label }}
            </el-radio-button>
          </el-radio-group>
        </el-form-item>
      </template>
    </el-form>
    <template #footer>
      <el-button @click="visible = false">取消</el-button>
      <el-button type="primary" :loading="saving" @click="submit">保存设置</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.fee-preset-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}
.fee-preset-tip {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.fee-hint {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  line-height: 1.4;
  margin-top: 4px;
}
</style>
