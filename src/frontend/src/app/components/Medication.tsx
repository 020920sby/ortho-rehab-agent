{/* 2026-05-03 新增：用药计划管理页面 - 勾选打卡、提醒开关、API持久化 */}
import { useState, useEffect, useCallback } from 'react';
import { Button } from './ui/button';
import { ArrowLeft, Pill, Clock, Check, Loader2 } from 'lucide-react';
import { toast } from 'sonner';
import { usePatient } from '../App';
import { logMedication, getMedications } from '../../services/api';

interface MedicationItem {
  drug_name: string;
  dosage: string;
  frequency: string;
  notes: string;
  taken: boolean;
  source_order_id?: number;
  confirmed?: boolean;
}

interface MedicationProps {
  onBack: () => void;
}

export function Medication({ onBack }: MedicationProps) {
  const { patientId } = usePatient();
  const [medications, setMedications] = useState<MedicationItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [logging, setLogging] = useState<string | null>(null);
  const [sourceMessage, setSourceMessage] = useState('');

  const fetchMeds = useCallback(async () => {
    try {
      setLoading(true);
      setFailed(false);
      // 用药执行清单只来自已确认医嘱；不生成默认药物。
      const result = await getMedications(patientId);
      const logs = result.logs || [];
      const logMap = new Map(
        logs.map((log: Record<string, unknown>) => [String(log.drug_name || ''), log])
      );
      setMedications(
        (result.medications || []).map((med) => ({
          drug_name: med.drug_name,
          dosage: med.dosage || '',
          frequency: med.frequency || '',
          notes: med.notes || '',
          taken: Boolean(logMap.get(med.drug_name)?.taken),
          source_order_id: med.source_order_id,
          confirmed: med.confirmed,
        }))
      );
      setSourceMessage(result.message || '');
    } catch {
      setMedications([]);
      setFailed(true);
    } finally {
      setLoading(false);
    }
  }, [patientId]);

  useEffect(() => {
    fetchMeds();
  }, [fetchMeds]);

  const handleToggleTaken = async (drugName: string, currentTaken: boolean) => {
    try {
      setLogging(drugName);
      await logMedication(patientId, {
        drug_name: drugName,
        taken: !currentTaken,
      });
      setMedications((prev) =>
        prev.map((m) => (m.drug_name === drugName ? { ...m, taken: !currentTaken } : m))
      );
      toast.success(!currentTaken ? `已记录：${drugName} 已服用` : `已取消：${drugName}`);
    } catch {
      toast.error('记录失败，请稍后重试');
    } finally {
      setLogging(null);
    }
  };

  const takenCount = medications.filter((m) => m.taken).length;
  const totalCount = medications.length;

  if (loading) {
    return (
      <div className="min-h-screen bg-gray-50 flex items-center justify-center">
        <Loader2 className="w-8 h-8 text-[color:var(--green)] animate-spin" />
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-gray-50">
      {/* Header */}
      <div className="bg-white px-4 py-6 shadow-sm sticky top-0 z-10">
        <button onClick={onBack}
          className="flex items-center gap-2 mb-3 text-gray-600 hover:text-gray-900 min-h-[44px]">
          <ArrowLeft className="w-5 h-5" /><span>返回</span>
        </button>
        <h1 className="font-semibold text-xl mb-1">用药记录</h1>
        {totalCount > 0 && <p className="text-sm text-gray-600">今日已标记服用 {takenCount} / {totalCount} 项</p>}
      </div>

      {/* Medication List */}
      <div className="px-4 pt-6 pb-24 space-y-3">
        {failed ? <div className="retry" role="alert">用药清单加载失败
          <button onClick={fetchMeds}>重试</button></div> :
          medications.length === 0 && (
            <div className="text-center py-12">
              <Pill className="w-12 h-12 text-gray-400 mx-auto mb-3" />
              <p className="text-gray-700">暂无可执行用药清单</p>
              <p className="text-sm text-gray-600 mt-2">仅显示已核对医嘱中的药物。</p>
            </div>
          )}
        {medications.length > 0 && sourceMessage && (
          <div className="bg-blue-50 border border-blue-200 rounded-xl p-3 text-xs text-blue-800">
            {sourceMessage}
          </div>
        )}
        {medications.map((med, index) => (
          <div key={index}
            className={`bg-white rounded-2xl p-4 shadow-sm transition-opacity ${med.taken ? 'opacity-60' : ''}`}
          >
            <div className="flex items-start gap-3">
              {/* 2026-05-03 修复：服药勾选框 */}
              <button
                onClick={() => handleToggleTaken(med.drug_name, med.taken)}
                disabled={logging === med.drug_name}
                className={`flex-shrink-0 mt-1 w-7 h-7 rounded-full border-2 flex items-center justify-center transition-colors min-h-[44px] min-w-[44px] ${
                  med.taken ? 'bg-[#207454] border-[#207454]' : 'border-gray-300 hover:border-[#207454]'
                }`}
              >
                {logging === med.drug_name ? (
                  <Loader2 className="w-4 h-4 text-white animate-spin" />
                ) : med.taken ? (
                  <Check className="w-4 h-4 text-white" />
                ) : null}
              </button>
              <div className="flex-1">
                <div className="flex items-start justify-between mb-1">
                  <h3 className={`font-semibold ${med.taken ? 'line-through text-gray-400' : ''}`}>
                    {med.drug_name}
                  </h3>
                  {med.taken && (
                    <span className="text-xs text-[#207454] bg-green-50 px-2 py-1 rounded">已服用</span>
                  )}
                </div>
                <div className="flex items-center gap-3 text-sm text-gray-600 mb-1">
                  <span className="flex items-center gap-1">
                    <Pill className="w-4 h-4" />{med.dosage}
                  </span>
                  {med.frequency && (
                    <span className="flex items-center gap-1">
                      <Clock className="w-4 h-4" />{med.frequency}
                    </span>
                  )}
                </div>
                {med.notes && (
                  <p className="text-xs text-gray-400 mt-1">{med.notes}</p>
                )}
              </div>
            </div>
          </div>
        ))}

        {/* Daily Summary */}
        {totalCount > 0 && (
          <div className={`rounded-2xl p-4 ${takenCount === totalCount ? 'bg-green-50 border border-green-200' : 'bg-blue-50 border border-blue-200'}`}>
            <p className="text-sm text-center">
              {takenCount === totalCount
                ? '今日清单均已标记服用'
                : `还有 ${totalCount - takenCount} 项未标记`}
            </p>
          </div>
        )}
      </div>

      {/* Bottom action */}
      <div className="fixed bottom-0 left-0 right-0 bg-white border-t border-gray-200 p-4">
        <Button onClick={onBack} className="w-full bg-[var(--green)] hover:bg-[var(--deep)] h-12 text-base">
          返回总览
        </Button>
      </div>
    </div>
  );
}
