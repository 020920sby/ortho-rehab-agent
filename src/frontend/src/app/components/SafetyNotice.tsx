import { AlertTriangle, ShieldCheck, ShieldQuestion } from 'lucide-react';
import type { SafetyResult } from '../../services/api';

type State = SafetyResult & {
  plan_execution_status: string;
  review_task_id: number | null;
  assessed_at: string;
};

export function canRefresh(safety: State | null) {
  return safety?.safety_status === 'completed'
    && (safety.safety_level === 'normal' || safety.safety_level === 'attention')
    && !safety.requires_doctor_review
    && !safety.plan_execution_status.startsWith('blocked');
}

function explain(s: State | null) {
  if (!s) return ['muted', '暂时无法读取评估', '请检查网络并重试。'];
  if (s.safety_level === 'emergency' || s.plan_execution_status === 'blocked_emergency')
    return ['danger', '紧急风险，请立即就医或拨打 120', '暂停训练，平台未通知医生。请勿等待线上回复。'];
  if (s.plan_execution_status === 'blocked_rejected')
    return ['warn', '计划未通过复核', '请联系医生核对，更新反馈后再评估。'];
  if (s.safety_status === 'not_evaluated') return ['muted', '尚未评估', '记录今天的状态后查看评估结果。'];
  if (s.plan_execution_status === 'allowed_with_monitoring' && !s.review_task_id)
    return ['warn', '执行时需留意变化', '请按已核对的计划记录训练情况。'];
  if (s.safety_status !== 'completed' || !s.safety_level)
    return ['warn', '安全评估未完成', '请暂停训练并联系医生核对。平台未自动通知医生。'];
  if (s.review_task_id || s.plan_execution_status === 'blocked_pending_review')
    return ['warn', '需要医生复核', '请暂停训练并主动联系医生。平台未自动通知医生。'];
  if (s.requires_doctor_review || s.safety_level === 'warning')
    return ['warn', '需要关注', '请联系医生确认后续安排。'];
  if (s.safety_level === 'attention') return ['warn', '需要留意变化', '请关注本次评估提示。'];
  if (s.plan_execution_status === 'stale')
    return ['muted', '此前计划已失效', '请核对今日打卡，再更新计划。'];
  return ['ok', '本次评估未见预警', '训练安排以当前可执行计划为准。'];
}

export function SafetyNotice({ safety }: { safety: State | null }) {
  const [tone, title, text] = explain(safety);
  const Icon = tone === 'ok' ? ShieldCheck : tone === 'muted' ? ShieldQuestion : AlertTriangle;
  return (
    <section className={`notice ${tone}`} role={tone === 'danger' ? 'alert' : 'status'}>
      <Icon size={23} />
      <div>
        <strong>{title}</strong>
        <p>{text}</p>
        {tone === 'warn' && safety?.safety_status === 'completed' && safety.safety_recommendation &&
          <p>{safety.safety_recommendation}</p>}
        {safety?.review_task_id && <small>复核记录 #{safety.review_task_id}</small>}
      </div>
      {safety?.assessed_at && <time dateTime={safety.assessed_at}>
        {safety.assessed_at.slice(0, 16).replace('T', ' ')}
      </time>}
    </section>
  );
}
