import { useState, useEffect } from 'react';
import { ArrowRight, CalendarDays, ChartNoAxesColumn, ChevronRight, ClipboardCheck, FileText, Footprints, Pill, RefreshCw } from 'lucide-react';
import { PageType, usePatient } from '../App';
import { getPatient, getExercises, getFollowups, getTodaySafety, getTodayCheckIn, refreshPlan } from '../../services/api';
import { SafetyNotice, canRefresh } from './SafetyNotice';
import { toast } from 'sonner';

const surgeries: Record<string, string> = { TKA: '全膝关节置换', THA: '全髋关节置换', ACL: '前交叉韧带重建' };
const walking: Record<string, string> = {
  bed: '卧床', walker: '助行器', 'double-crutch': '双拐辅助', 'single-crutch': '单拐辅助', independent: '自主行走',
};

async function loadOverview(id: string) {
  const [patient, training, followups, safety, checkin] = await Promise.allSettled([
    getPatient(id), getExercises(id), getFollowups(id, true), getTodaySafety(id), getTodayCheckIn(id),
  ]);
  return {
    info: patient.status === 'fulfilled' ? patient.value : null,
    training: training.status === 'fulfilled' ? training.value : null,
    next: followups.status === 'fulfilled' ? followups.value.next_followup : null,
    safety: safety.status === 'fulfilled' ? safety.value : null,
    checkin: checkin.status === 'fulfilled' ? checkin.value : null,
    partial: [patient, training, followups, safety, checkin].some(r => r.status === 'rejected'),
  };
}

export function Overview({ onNavigate }: { onNavigate: (page: PageType) => void }) {
  const { patientId, patientName } = usePatient();
  const [data, setData] = useState<Awaited<ReturnType<typeof loadOverview>>>();
  const [reload, setReload] = useState(0);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let current = true;
    loadOverview(patientId).then(result => { if (current) setData(result); });
    return () => { current = false; };
  }, [patientId, reload]);

  async function update() {
    setBusy(true);
    try {
      await refreshPlan(patientId);
    } catch {
      toast.error('计划没有更新，请核对最新评估。');
    } finally {
      setData(undefined);
      setReload(n => n + 1);
      setBusy(false);
    }
  }

  if (!data) return <div className="loading" role="status">正在加载档案…</div>;
  const { info, training, next, safety, checkin } = data;
  const now = new Date();
  const greeting = now.getHours() < 12 ? '早上好' : now.getHours() < 18 ? '下午好' : '晚上好';
  const count = training?.exercises.length || 0;
  const done = training?.exercises.filter(e => e.completed).length || 0;
  const allowed = !!training && !training.blocked && count > 0 &&
    ['allowed', 'allowed_with_monitoring'].includes(safety?.plan_execution_status ?? '');
  const ready = info?.surgery_type && info.surgery_date && info.days_post_op >= 0;
  const supported = ready && Object.hasOwn(surgeries, info.surgery_type);
  const canUpdate = supported && !allowed && checkin && canRefresh(safety) && training &&
    ['missing', 'stale'].includes(training.execution_status);
  const emergency = safety?.safety_level === 'emergency';
  const shortcuts = [
    { page: 'followup-plan', icon: CalendarDays, title: '复诊计划', detail: next?.followup_date || '查看或添加日程' },
    { page: 'medication', icon: Pill, title: '用药记录', detail: '来自已确认医嘱' },
    { page: 'order-records', icon: FileText, title: '医嘱记录', detail: '核对解析结果' },
  ] as const;
  return (
    <div className="dashboard">
      <section className="hello">
        <div>
          <time>{now.toLocaleDateString('zh-CN', { month: 'long', day: 'numeric', weekday: 'long' })}</time>
          <h1>{greeting}{info?.name && info.name !== patientId ? `，${info.name}` : ''}</h1>
          {!info?.name || info.name === patientId ? <p className="file-id">档案 {patientName || patientId}</p> : null}
          {ready ? <p><span>{surgeries[info.surgery_type] || info.surgery_type}</span>
            <span>术后第 {info.days_post_op} 天{info.recovery_phase && ` · ${info.recovery_phase}`}</span></p> :
            <button className="inline-link" onClick={() => onNavigate('profile')}>完善手术信息 <ArrowRight size={16}/></button>}
        </div>
      </section>
      {data.partial && <div className="retry" role="alert">部分资料加载失败，暂时无法确认完整状态。
        <button onClick={() => setReload(n => n + 1)}>重试</button></div>}
      <SafetyNotice safety={safety} />
      <div className="overview-grid">
        <section className="panel day-plan">
          <h2>今日安排</h2>
          <div className="task">
            <span className="choice-icon"><ClipboardCheck /></span>
            <div><h3>康复打卡</h3><p>{checkin ? '今日已记录，可核对或修改' : '记录疼痛、活动度和症状'}</p></div>
            <button className={checkin || emergency ? 'secondary' : 'primary'} onClick={() => onNavigate('checkin')}>
              {checkin ? '查看记录' : '去打卡'}<ArrowRight size={16}/></button>
          </div>
          <div className="task">
            <span className="choice-icon ochre"><Footprints /></span>
            <div>
              <h3>康复训练</h3>
              <p>{allowed ? `已完成 ${done} / ${count} 项` : canUpdate ? '根据本次打卡生成计划' :
                !training ? '计划加载失败' : emergency ? '训练已暂停' : training.reason || '暂无可执行计划'}</p>
            </div>
            {canUpdate ? <button className="primary" onClick={update} disabled={busy}>
              <RefreshCw size={15} className={busy ? 'animate-spin' : ''}/>{busy ? '生成中' : '更新计划'}
            </button> : <button className={allowed ? 'primary' : 'secondary'} onClick={() => onNavigate('training')}>
              {allowed ? '查看训练' : '查看状态'}<ChevronRight size={16}/>
            </button>}
          </div>
          {allowed && <progress max={count} value={done} aria-label="训练完成进度" />}
        </section>
        <section className="panel readings">
          <div className="section-title"><h2>今日状态</h2>
            <button className="inline-link" onClick={() => onNavigate('progress-detail')}>
              <ChartNoAxesColumn size={17}/>康复进度 <ChevronRight size={15}/>
            </button>
          </div>
          <dl>
            <div><dt>疼痛评分</dt><dd>{checkin ? `${checkin.pain_score} / 10` : '未记录'}</dd></div>
            <div><dt>关节活动度</dt><dd>{checkin?.rom || '未记录'}</dd></div>
            <div><dt>行走能力</dt><dd>{checkin?.walking_ability ? walking[checkin.walking_ability] || checkin.walking_ability : '未记录'}</dd></div>
          </dl>
        </section>
      </div>
      <div className="panel shortcuts">
        {shortcuts.map(({page, icon: Icon, title, detail}) =>
          <button key={page} onClick={() => onNavigate(page)}>
            <Icon size={21}/><span>{title}<small>{detail}</small></span><ChevronRight size={18}/>
          </button>)}
      </div>
      <footer>仅供模拟演示 · 平台不发送紧急通知</footer>
    </div>
  );
}
