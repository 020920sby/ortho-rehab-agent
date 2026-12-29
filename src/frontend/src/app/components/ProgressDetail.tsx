import { useEffect, useState } from 'react';
import { Download, ArrowLeft } from 'lucide-react';
import { LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer } from 'recharts';
import { usePatient } from '../App';
import { getProgress, ProgressData } from '../../services/api';

const status = (v: boolean | null) => v === null ? '未记录' : v ? '已全部完成' : '有未完成项';

function download(records: ProgressData['daily_records']) {
  const lines = ['日期,疼痛评分,屈曲角度,训练记录', ...records.map(r =>
    [r.date, r.pain ?? '', r.rom ?? '', status(r.training_complete)].join(','))];
  const url = URL.createObjectURL(new Blob(['\uFEFF' + lines.join('\r\n')], { type: 'text/csv;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = '康复记录.csv';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function ProgressDetail({ onBack }: { onBack: () => void }) {
  const { patientId } = usePatient();
  const [pain, setPain] = useState(true);
  const [data, setData] = useState<ProgressData | null>();
  useEffect(() => {
    let active = true;
    getProgress(patientId).then(v => { if (active) setData(v); }).catch(() => { if (active) setData(null); });
    return () => { active = false; };
  }, [patientId]);

  const points = (data?.daily_records || []).map(r => ({
    date: r.date, value: pain ? r.pain : r.rom,
  })).reverse();
  const observed = points.filter(p => p.value !== null);
  const unit = pain ? ' 分' : '°';
  return <div className="workspace">
    <button className="back" onClick={onBack}><ArrowLeft size={18}/>返回总览</button>
    <div className="section-title"><h1>康复进度</h1>
      <button className="secondary" disabled={!points.length} onClick={() => data && download(data.daily_records)}>
        <Download size={16}/>导出 CSV
      </button>
    </div>
    <p>按日期展示最近 30 条记录，空缺表示未记录。</p>
    {data === undefined ? <div role="status">加载中…</div> : !data ?
      <p role="alert">暂时无法加载进度，请稍后重试。</p> : <div className="stack">
      <section className="panel">
        <div className="section-title">
          <div className="segment">
            <button aria-pressed={pain} onClick={() => setPain(true)}>疼痛评分</button>
            <button aria-pressed={!pain} onClick={() => setPain(false)}>屈曲角度</button>
          </div>
          {!!observed.length && <span>最近一次　<strong>{observed.at(-1)?.value}{unit}</strong></span>}
        </div>
        {observed.length < 2 ? <div className="empty">
          {observed.length === 0 ? '暂无测量记录' : '目前只有一次测量，暂不判断趋势。'}
        </div> : <div className="chart">
          <ResponsiveContainer width="100%" height={228}>
            <LineChart data={points} margin={{ top: 10, right: 23 }}>
              <CartesianGrid stroke="#e7eeeb" vertical={false} />
              <XAxis dataKey="date" tickFormatter={s => s.slice(5)} tick={{ fontSize: 12 }} axisLine={false} tickLine={false}/>
              <YAxis width={34} domain={pain ? [0, 10] : [0, 'auto']} tick={{ fontSize: 12 }} axisLine={false} tickLine={false}/>
              <Tooltip />
              <Line name={pain ? '疼痛评分' : '屈曲角度'} type="linear" dataKey="value" unit={unit}
                stroke="#14756a" strokeWidth={2.5} dot={{ r: 3 }} isAnimationActive={false}/>
            </LineChart>
          </ResponsiveContainer>
        </div>}
      </section>
      <section className="panel">
        <h2>每日记录</h2>
        {!points.length ? <div className="empty">完成打卡或登记训练后，记录会出现在这里。</div> :
          <table className="records">
            <thead><tr><th>日期</th><th>疼痛</th><th>屈曲</th><th>训练</th></tr></thead>
            <tbody>{data.daily_records.map(r => <tr key={r.date}>
              <td>{r.date}</td><td>{r.pain === null ? '—' : `${r.pain}/10`}</td>
              <td>{r.rom === null ? '—' : `${r.rom}°`}</td><td>{status(r.training_complete)}</td>
            </tr>)}</tbody>
          </table>}
      </section>
    </div>}
  </div>;
}
