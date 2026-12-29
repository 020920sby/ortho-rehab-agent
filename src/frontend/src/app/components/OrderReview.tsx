import { Loader2 } from 'lucide-react';

const fields = [
  ['patient_name', '患者姓名'], ['surgery_type', '手术类型'], ['surgery_date', '手术日期'],
  ['surgical_procedure', '手术名称'], ['diagnosis', '诊断'], ['doctor_name', '主治医生'],
  ['rehabilitation_plan', '康复指导'], ['weight_bearing', '负重限制'], ['rom_target', '活动度目标'],
  ['precautions', '注意事项'], ['special_instructions', '特殊说明'], ['follow_up', '随访安排'],
];

interface Props {
  parsed: Record<string, unknown>;
  preview: string;
  confirmed: boolean;
  busy: boolean;
  onConfirm?: () => void;
}

export function OrderReview({parsed, preview, confirmed, busy, onConfirm}: Props) {
  const medications = Array.isArray(parsed.medications) ? parsed.medications : [];
  return (
    <div className="order-review">
      <h3>{confirmed ? '已核对解析结果' : '请与医嘱原件逐项核对'}</h3>
      <dl>
        {fields.map(([key, label]) => {
          const value = parsed[key];
          const text = Array.isArray(value) ? value.join('、') : String(value ?? '');
          return text && <div key={key}><dt>{label}</dt><dd>{text}</dd></div>;
        })}
        {medications.map((m, index) =>
          <div key={index}><dt>用药 {index + 1}</dt>
            <dd>{m && typeof m === 'object'
              ? [m.drug_name, m.dosage, m.frequency, m.duration, m.notes].filter(Boolean).join(' · ')
              : String(m)}</dd>
          </div>)}
      </dl>
      {preview && <details><summary>查看原文节选</summary><p>{preview}</p></details>}
      {confirmed ? <p>已核对的用药会列入清单，康复限制会用于后续评估。此操作不代表医生批准训练。</p>
        : onConfirm ? <>
          <p>确认后用药将列入清单。如有康复限制，旧计划会暂停，需重新评估。信息有误或不完整时，请勿确认。</p>
          <button className="primary" onClick={onConfirm} disabled={busy}>
            {busy && <Loader2 className="animate-spin" size={17}/>}已与原件核对，确认解析结果
          </button>
        </> : <p role="alert">记录未保存，请重新上传。当前内容不会进入清单或训练计划。</p>}
    </div>
  );
}
