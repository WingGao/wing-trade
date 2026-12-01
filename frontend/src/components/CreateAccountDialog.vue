<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import type { Account, Currency, FeeChargeSide } from '../api/types'
import { useAccountsStore } from '../stores/accounts'
import {
  DEFAULT_CN_ACCOUNT_FEE_FORM,
  FEE_CHARGE_SIDE_OPTIONS,
  isValidMinFeeInput,
  isValidWanInput,
  wanToRateString,
} from '../utils/accountFees'
import { useViewport } from '../utils/viewport'

const props = defineProps<{ defaultCurrency?: Currency }>()
const emit = defineEmits<{ created: [account: Account] }>()
const visible = defineModel<boolean>({ default: false })
const accountsStore = useAccountsStore()
const { isMobile } = useViewport()
const saving = ref(false)
const form = reactive<{
  name: string
  currency: Currency
  broker: string
  commissionWan: string
  commissionMin: string
  commissionSide: FeeChargeSide
  stampDutyWan: string
  stampDutySide: FeeChargeSide
}>({
  name: '',
  currency: 'USD',
  broker: '',
  ...DEFAULT_CN_ACCOUNT_FEE_FORM,
})

const isCNY = computed(() => form.currency === 'CNY')

/** 将费率表单重置为新建 CNY 账户推荐默认值。 */
function resetDefaultCnFees(): void {
  form.commissionWan = DEFAULT_CN_ACCOUNT_FEE_FORM.commissionWan
  form.commissionMin = DEFAULT_CN_ACCOUNT_FEE_FORM.commissionMin
  form.commissionSide = DEFAULT_CN_ACCOUNT_FEE_FORM.commissionSide
  form.stampDutyWan = DEFAULT_CN_ACCOUNT_FEE_FORM.stampDutyWan
  form.stampDutySide = DEFAULT_CN_ACCOUNT_FEE_FORM.stampDutySide
}

/** 打开弹窗时按默认币种初始化表单与默认费率。 */
watch(visible, (open) => {
  if (!open) return
  const currency = props.defaultCurrency ?? 'USD'
  form.currency = currency
  form.name = currency === 'USD' ? '美股账户' : 'A股账户'
  form.broker = ''
  resetDefaultCnFees()
})

/** 校验并提交新建资金账户请求。 */
async function submit(): Promise<void> {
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
    const created = await accountsStore.createAccount({
      name: form.name,
      currency: form.currency,
      broker: form.broker || null,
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
    ElMessage.success(`已创建 ${created.currency} 账户「${created.name}」`)
    visible.value = false
    emit('created', created)
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '创建账户失败')
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <el-dialog v-model="visible" title="新建资金账户" :width="isMobile ? '94vw' : '460px'">
    <el-form :label-position="isMobile ? 'top' : 'right'" :label-width="isMobile ? undefined : '92px'">
      <el-form-item label="结算币种">
        <el-radio-group v-model="form.currency">
          <el-radio-button value="USD">USD 美元（美股）</el-radio-button>
          <el-radio-button value="CNY">CNY 人民币（A股/基金）</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item label="账户名称">
        <el-input v-model="form.name" maxlength="64" placeholder="例如：盈透美股 / 招商证券" />
      </el-form-item>
      <el-form-item label="券商（选填）">
        <el-input v-model="form.broker" maxlength="64" placeholder="例如：IBKR / 富途 / 华泰" />
      </el-form-item>

      <template v-if="isCNY">
        <el-divider content-position="left">A 股默认交易费率</el-divider>
        <el-form-item label="佣金费率">
          <el-input v-model="form.commissionWan" inputmode="decimal" placeholder="如 2 表示万2">
            <template #prepend>万分之</template>
          </el-input>
          <div class="fee-hint">填 2 表示万 2（0.02%），填 0 表示不自动计算佣金</div>
        </el-form-item>
        <el-form-item label="最低佣金">
          <el-input v-model="form.commissionMin" inputmode="decimal" placeholder="默认 5，0 表示免五">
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
      <el-button type="primary" :loading="saving" @click="submit">创建并切换</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.fee-hint {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  line-height: 1.4;
  margin-top: 4px;
}
</style>
