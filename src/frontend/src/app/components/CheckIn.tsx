import { useEffect, useState } from 'react';
import { ArrowLeft, Check, RefreshCw } from 'lucide-react';
import { toast } from 'sonner';
import { usePatient } from '../App';
import {
  submitCheckIn, refreshPlan, getTodayCheckIn, formatError,
  CheckInResult, PlanRefreshResult,
} from '../../services/api';
import { SafetyNotice, canRefresh } from './SafetyNotice';

const symptoms = {
  小腿肿胀: 'calf_swelling', 小腿疼痛: 'calf_pain', 切口发红: 'wound_redness', 发热: 'fever',
  关节弹响: 'sudden_pop', 无法承重: 'unable_to_bear_weight', 突然发作: 'acute_onset', 快速肿胀: 'rapid_swelling',
  其他: 'other',
};
const options = [['yes', '有'], ['no', '无'], ['unknown', '不确定']] as const;
type Answers = Record<string, 'yes' | 'no' | 'unknown'>;

export function CheckIn({ onBack }: { onBack: () => void }) {
  const { patientId } = usePatient();
  const [pain, setPain] = useState<number | null>(null);
  const [walking, setWalking] = useState('');
  const [rom, setRom] = useState('');
  const [answers, setAnswers] = useState<Answers>({});
  const [feedback, setFeedback] = useState('');
  const [state, setState] = useState<'loading' | 'error' | 'editing' | 'new'>('loading');
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<CheckInResult | PlanRefreshResult | null>(null);
  const [refreshFailed, setRefreshFailed] = useState(false);

  useEffect(() => {
    let active = true;
    getTodayCheckIn(patientId).then(entry => {
      if (!active) return;
      setState(entry ? 'editing' : 'new');
      if (!entry) return;
      setPain(entry.pain_score);
      setRom(entry.rom);
      setWalking(entry.walking_ability);
      setFeedback(entry.daily_feedback);
      const previous: Answers = {};
      for (const [name, field] of Object.entries(symptoms)) {
        const value = entry.structured_symptoms?.[field];
        previous[name] = value === true || entry.symptoms.includes(name) ? 'yes' : value === false ? 'no' : 'unknown';
      }
      setAnswers(previous);
    }).catch(() => { if (active) setState('error'); });
    return () => { active = false; };
  }, [patientId]);

  async function submit() {
    if (busy || pain === null) return;
    const explicit = Object.entries(answers).filter(([, value]) => value !== 'unknown');
    setBusy(true);
    try {
      const saved = await submitCheckIn({
        patient_id: patientId, pain_score: pain, walking_ability: walking, rom, daily_feedback: feedback,
        symptoms: explicit.filter(([, value]) => value === 'yes').map(([name]) => name),
        symptom_answers: Object.fromEntries(explicit.map(([name, value]) => [name, value === 'yes'])),
      });
      setResult(saved);
    } catch (err) {
      toast.error(formatError(err));
    } finally {
      setBusy(false);
    }
  }

  async function updatePlan() {
    setBusy(true);
    try {
      setResult(await refreshPlan(patientId));
    } catch {
      setRefreshFailed(true);
    } finally {
      setBusy(false);
    }
  }

  if (result) {
    return <div className="result panel">
      <div className="recorded"><Check size={18}/>今日记录已保存</div>
      {refreshFailed ? <div role="alert" className="notice warn">未能确认计划更新结果。请返回总览核对评估状态，暂停执行旧计划。</div>
        : <SafetyNotice safety={result} />}
      {result.plan_status === 'stale' && <p>此前计划已失效，请勿继续执行。</p>}
      {!refreshFailed && 'daily_plan' in result && canRefresh(result) && <p>计划已更新，可在今日总览中查看。</p>}
      {!refreshFailed && 'checkin_date' in result && canRefresh(result) &&
        <button className="primary" disabled={busy} onClick={updatePlan}>
          <RefreshCw size={17} className={busy ? 'animate-spin' : ''} />{busy ? '生成中…' : '更新今日康复计划'}
        </button>}
      <button disabled={busy} className="secondary" onClick={onBack}>返回总览</button>
    </div>;
  }

  return <div className="workspace">
    <button className="back" onClick={onBack}><ArrowLeft size={18}/>返回总览</button>
    <h1>每日康复打卡</h1>
    {state === 'loading' ? <p role="status">正在读取今日记录…</p> :
      state === 'error' ? <p role="alert">无法读取今日记录，请稍后重新进入。</p> : <>
      <p>{state === 'editing' ? '已载入今天的记录。保存后将更新本次打卡并重新评估。' : '请选择疼痛评分。没有测量的项目可以留空。'}</p>
      <form onSubmit={e => { e.preventDefault(); submit(); }}>
        <div className="check-grid">
          <div className="stack">
            <section className="panel">
              <h2 id="pain">今天的疼痛程度</h2>
              <div role="group" aria-labelledby="pain" className="pain-options">
                {Array.from({ length: 11 }, (_, n) => (
                  <button key={n} type="button" aria-pressed={pain === n} onClick={() => setPain(n)}>{n}</button>
                ))}
              </div>
              <div className="scale"><span>0 无痛</span><span>10 剧痛</span></div>
            </section>
            <section className="panel form-panel">
              <h2>活动情况</h2>
              <label>关节活动度
                <input placeholder="例如屈曲 90 度，未测可留空" value={rom} onChange={e => setRom(e.target.value)} />
              </label>
              <label>行走能力
                <select value={walking} onChange={e => setWalking(e.target.value)}>
                  <option value="">未记录</option><option value="bed">卧床</option>
                  <option value="walker">助行器</option><option value="double-crutch">双拐辅助</option>
                  <option value="single-crutch">单拐辅助</option><option value="independent">自主行走</option>
                </select>
              </label>
              <label>今天的感受
                <textarea value={feedback} onChange={e => setFeedback(e.target.value)} placeholder="哪里不舒服？和昨天相比有什么变化？" />
              </label>
            </section>
          </div>
          <section className="panel">
            <h2>不适症状</h2>
            <p>未选择的项目将保留为不确定。</p>
            {Object.keys(symptoms).map(name => (
              <div className="symptom" key={name} role="group" aria-label={name}>
                <span>{name}</span>
                {options.map(([value, label]) => (
                  <button type="button" key={value} data-answer={value}
                    aria-pressed={(answers[name] ?? 'unknown') === value}
                    onClick={() => setAnswers(prev => ({ ...prev, [name]: value }))}>{label}</button>
                ))}
              </div>
            ))}
          </section>
        </div>
        <div className="submit-row">
          <small>{pain === null ? '请选择 0 至 10 分中的一项' : '提交后进行安全评估，计划需另行更新。'}</small>
          <button className="primary" type="submit" disabled={busy || pain === null}>
            {busy ? '正在提交…' : state === 'editing' ? '保存修改' : '提交今日打卡'}
          </button>
        </div>
      </form>
    </>}
  </div>;
}
