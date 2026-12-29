{/* 2026-06-01: 欢迎引导页 — 新用户首次打开的空状态 */}
import { useState, useEffect } from 'react';
import { ShieldCheck, LockKeyhole, ArrowRight, FileUp, Upload, Users, UserPlus, ChevronRight, FileText, Loader2, Stethoscope } from 'lucide-react';
import { Button } from './ui/button';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from './ui/dialog';
import { Input } from './ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './ui/select';
import { toast } from 'sonner';
import { Brand } from './Brand';
import { uploadOrder, listPatients, updatePatient, PatientListItem } from '../../services/api';


interface WelcomePageProps {
  onPatientSelected: (patientId: string, patientName: string) => void;
}

export function WelcomePage({ onPatientSelected }: WelcomePageProps) {
  const offline = !!document.querySelector('meta[name="offline-demo"]');
  const [showPatientSelector, setShowPatientSelector] = useState(false);
  const [showQuickCreate, setShowQuickCreate] = useState(false);
  const [showOrderUpload, setShowOrderUpload] = useState(false);

  return (
    <main className="welcome">
      <header className="welcome-header">
        <Brand />
        <span><ShieldCheck size={17}/>{offline ? '离线演示' : '演示环境'}</span>
      </header>
      <div className="welcome-body">
        <section className="cover">
          <div className="cover-copy">
            <h1>一步一步，<br />回到日常。</h1>
            <p>记录变化，跟进每一天的康复计划。</p>
          </div>
        </section>
        <section className="start-panel">
          <h2>打开康复档案</h2>
          <p>选择已有档案，或为首次使用创建一份。</p>
          <button className="primary action" onClick={() => setShowPatientSelector(true)}>
            <Users size={21}/> 选择已有档案 <ArrowRight size={20}/>
          </button>
          <div className="separator">新建档案</div>
          <button className="action choice" onClick={() => setShowQuickCreate(true)}>
            <span className="choice-icon"><UserPlus size={22}/></span>
            <span>手动创建<small>填写档案编号和手术信息</small></span>
            <ChevronRight size={18}/>
          </button>
          <button className="action choice" disabled={offline} onClick={() => setShowOrderUpload(true)}>
            <span className="choice-icon ochre"><FileUp size={22}/></span>
            <span>从病历导入<small>{offline ? '离线演示未连接解析服务' : '解析出院小结，核对后建档'}</small></span>
            <ChevronRight size={18}/>
          </button>
          <p className="privacy-note"><LockKeyhole size={15}/>{offline ? '使用临时档案与模拟回复，关闭服务后记录将清除。' : '请用模拟资料。导入和 AI 功能可能向模型服务发送内容。'}</p>
        </section>
      </div>
      <footer>本应用用于技术演示，不能替代专业医疗判断。紧急情况请立即就医或拨打 120。</footer>
      {/* ── 弹窗 1: 患者选择器 ────────────────────── */}
      <PatientSelectorDialog
        open={showPatientSelector}
        onOpenChange={setShowPatientSelector}
        onSelect={(id, name) => {
          onPatientSelected(id, name);
          setShowPatientSelector(false);
        }}
      />

      {/* ── 弹窗 2: 快速创建 ──────────────────────── */}
      <QuickCreateDialog
        open={showQuickCreate}
        onOpenChange={setShowQuickCreate}
        onCreated={(id, name) => {
          onPatientSelected(id, name);
          setShowQuickCreate(false);
        }}
      />

      {/* ── 弹窗 3: 上传病历创建 ──────────────────── */}
      <OrderUploadDialog
        open={showOrderUpload}
        onOpenChange={setShowOrderUpload}
        onPatientCreated={(id, name) => {
          onPatientSelected(id, name);
          setShowOrderUpload(false);
        }}
      />
    </main>
  );
}


// ═══════════════════════════════════════════════════════════
// 子组件：患者选择器弹窗
// ═══════════════════════════════════════════════════════════

function PatientSelectorDialog({
  open, onOpenChange, onSelect,
}: {
  open: boolean; onOpenChange: (v: boolean) => void;
  onSelect: (patientId: string, patientName: string) => void;
}) {
  const [patients, setPatients] = useState<PatientListItem[]>([]);
  const [loading, setLoading] = useState(false);

  const [loadError, setLoadError] = useState(false);
  useEffect(() => {
    if (!open) return;
    let active = true;
    setPatients([]);
    setLoading(true);
    setLoadError(false);
    listPatients()
      .then(list => { if (active) setPatients(list); })
      .catch(() => { if (active) setLoadError(true); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [open]);

  const surgeryLabels: Record<string, string> = {
    TKA: '膝关节置换', THA: '髋关节置换', ACL: '前交叉韧带重建',
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md max-h-[70vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Users className="w-5 h-5 text-[color:var(--green)]" />选择已有档案
          </DialogTitle>
        </DialogHeader>

        <div className="space-y-4 pt-2">
          {/* 数据库已有患者 */}
          <div>
            <p className="text-xs font-medium text-gray-500 mb-2">
              已有档案 {loading && <Loader2 className="w-3 h-3 inline animate-spin" />}
            </p>
            {patients.length === 0 && !loading ? (
              <p className="text-sm text-gray-400 text-center py-4">{loadError ? '档案加载失败，请检查后端服务并重新打开。' : '暂无档案，请返回手动创建或导入病历。'}</p>
            ) : (
              <div className="space-y-2">
                {patients.map((p) => (
                  <button
                    key={p.patient_id}
                    onClick={() => onSelect(p.patient_id, p.name || p.patient_id)}
                    className="w-full flex items-center gap-3 p-3 rounded-xl border border-gray-200 hover:border-[var(--green)] hover:bg-blue-50 transition-colors"
                  >
                    <div className="w-10 h-10 bg-blue-100 rounded-full flex items-center justify-center">
                      <Stethoscope className="w-5 h-5 text-[color:var(--green)]" />
                    </div>
                    <div className="flex-1 text-left">
                      <div className="font-medium text-sm">
                        {p.name || `患者 ${p.patient_id}`}
                      </div>
                      <div className="text-xs text-gray-400">
                        {p.surgery_type ? surgeryLabels[p.surgery_type] || p.surgery_type : '未设置手术类型'}
                        {p.days_post_op > 0 ? ` · 术后第${p.days_post_op}天` : ''}
                      </div>
                    </div>
                    <ChevronRight className="w-4 h-4 text-gray-300" />
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}


// ═══════════════════════════════════════════════════════════
// 子组件：手动创建档案
// ═══════════════════════════════════════════════════════════

function QuickCreateDialog({
  open, onOpenChange, onCreated,
}: {
  open: boolean; onOpenChange: (v: boolean) => void;
  onCreated: (patientId: string, patientName: string) => void;
}) {
  const [patientId, setPatientId] = useState('');
  const [surgeryType, setSurgeryType] = useState('');
  const [surgeryDate, setSurgeryDate] = useState('');
  const [creating, setCreating] = useState(false);

  const handleCreate = async () => {
    if (!patientId.trim()) { toast.error('请输入患者ID'); return; }
    if (!/^[\p{L}\p{N}_-]{1,50}$/u.test(patientId.trim()) || patientId.trim() === 'default') {
      toast.error('编号请使用 1 至 50 位文字、数字、下划线或短横线，避开 default');
      return;
    }
    setCreating(true);
    try {
      if ((await listPatients()).some(item => item.patient_id === patientId.trim())) {
        toast.error('该编号已存在，请选择已有档案');
        return;
      }
      await updatePatient(patientId.trim(), {
        surgery_type: surgeryType || undefined,
        surgery_date: surgeryDate || undefined,
      });
      toast.success('患者档案已创建');
      onCreated(patientId.trim(), patientId.trim());
    } catch {
      toast.error('创建失败');
    } finally {
      setCreating(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md max-h-[90dvh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <UserPlus className="w-5 h-5 text-[color:var(--green)]" />手动创建档案
          </DialogTitle>
        </DialogHeader>
        <div className="space-y-4 pt-2">
          <div>
            <label className="text-sm font-medium mb-1 block">档案编号 *</label>
            <Input
              value={patientId}
              onChange={(e) => setPatientId(e.target.value)}
              placeholder="例如：P001"
              className="min-h-[44px]"
            />
          </div>
          <div>
            <label className="text-sm font-medium mb-1 block">手术类型</label>
            <Select value={surgeryType} onValueChange={setSurgeryType}>
              <SelectTrigger className="min-h-[44px]">
                <SelectValue placeholder="选择手术类型（可跳过）" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="TKA">TKA（全膝关节置换）</SelectItem>
                <SelectItem value="THA">THA（全髋关节置换）</SelectItem>
                <SelectItem value="ACL">ACL（前交叉韧带重建）</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <div>
            <label className="text-sm font-medium mb-1 block">手术日期</label>
            <Input
              type="date"
              value={surgeryDate}
              onChange={(e) => setSurgeryDate(e.target.value)}
              className="min-h-[44px]"
            />
          </div>
          <Button
            onClick={handleCreate}
            disabled={!patientId.trim() || creating}
            className="w-full bg-[var(--green)] hover:bg-[var(--deep)] h-12"
          >
            {creating ? <Loader2 className="w-4 h-4 animate-spin mr-2" /> : null}
            创建并进入
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}


// ═══════════════════════════════════════════════════════════
// 子组件：上传病历 → 解析 → 创建患者
// ═══════════════════════════════════════════════════════════

function OrderUploadDialog({
  open, onOpenChange, onPatientCreated,
}: {
  open: boolean; onOpenChange: (v: boolean) => void;
  onPatientCreated: (patientId: string, patientName: string) => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [parsed, setParsed] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState('');
  const [confirming, setConfirming] = useState(false);

  const handleFileSelect = (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0];
    if (f) {
      const ext = f.name.split('.').pop()?.toLowerCase();
      const allowed = ['pdf', 'docx', 'txt', 'md', 'jpg', 'jpeg', 'png'];
      if (!allowed.includes(ext || '')) {
        toast.error(`不支持 .${ext}，支持：${allowed.join(', ')}`);
        return;
      }
      setFile(f);
      setParsed(null);
      setError('');
    }
  };

  const handleUpload = async () => {
    if (!file) return;
    setUploading(true);
    setError('');
    try {
      const result = await uploadOrder(file);
      if (result.error) {
        setError(result.error);
      } else {
        setParsed(result.parsed || {});
      }
    } catch {
      setError('上传失败，请检查网络');
    } finally {
      setUploading(false);
    }
  };

  const handleConfirmAndCreate = async () => {
    if (!parsed) return;
    setConfirming(true);
    try {
      const patientId = `P${Date.now().toString(36).toUpperCase()}`;
      await updatePatient(patientId, {
        name: parsed.patient_name || '',
        surgery_type: parsed.surgery_type || '',
        surgery_date: parsed.surgery_date || '',
      });
      toast.success(`患者档案已创建：${parsed.patient_name || patientId}`);
      onPatientCreated(patientId, (parsed.patient_name as string) || patientId);
    } catch {
      toast.error('创建患者失败');
    } finally {
      setConfirming(false);
    }
  };

  const handleReset = () => {
    setFile(null);
    setParsed(null);
    setError('');
  };

  const surgeryLabels: Record<string, string> = {
    TKA: '全膝关节置换', THA: '全髋关节置换', ACL: '前交叉韧带重建',
  };

  return (
    <Dialog open={open} onOpenChange={(v) => { onOpenChange(v); if (!v) handleReset(); }}>
      <DialogContent className="max-w-md max-h-[80vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <FileText className="w-5 h-5 text-[color:var(--green)]" />上传病历创建档案
          </DialogTitle>
        </DialogHeader>

        <div className="space-y-4 pt-2">
          {/* 文件选择 */}
          {!parsed && (
            <>
              <div
                className="border-2 border-dashed border-gray-300 rounded-xl p-8 text-center cursor-pointer hover:border-[var(--green)] transition-colors"
                onClick={() => document.getElementById('welcome-ocr-input')?.click()}
              >
                <input
                  id="welcome-ocr-input"
                  type="file"
                  accept=".pdf,.docx,.txt,.md,.jpg,.jpeg,.png"
                  onChange={handleFileSelect}
                  className="hidden"
                />
                {file ? (
                  <div className="space-y-2">
                    <FileText className="w-10 h-10 text-[color:var(--green)] mx-auto" />
                    <p className="text-sm font-medium">{file.name}</p>
                    <p className="text-xs text-gray-400">{(file.size / 1024).toFixed(0)} KB</p>
                  </div>
                ) : (
                  <div className="space-y-2">
                    <Upload className="w-10 h-10 text-gray-400 mx-auto" />
                    <p className="text-sm text-gray-600">点击选择出院小结或手术记录</p>
                    <p className="text-xs text-gray-400">支持 PDF、Word、图片</p>
                  </div>
                )}
              </div>

              <Button
                onClick={handleUpload}
                disabled={!file || uploading}
                className="w-full bg-[var(--green)] hover:bg-[var(--deep)] h-12"
              >
                {uploading ? <><Loader2 className="w-4 h-4 animate-spin mr-2" />AI 解析中...</> : '开始解析'}
              </Button>

              {error && (
                <div className="bg-red-50 rounded-xl p-4 text-sm text-red-700">{error}</div>
              )}
            </>
          )}

          {/* 解析结果确认 */}
          {parsed && (
            <div className="space-y-4">
              <div className="bg-green-50 rounded-xl p-4 space-y-3">
                <p className="text-sm font-medium text-green-700">请核对建档信息</p>
                <div className="grid grid-cols-2 gap-2 text-sm">
                  {Boolean(parsed.patient_name) && (
                    <div className="bg-white rounded-lg p-3">
                      <div className="text-xs text-gray-400">患者姓名</div>
                      <div className="font-medium">{String(parsed.patient_name)}</div>
                    </div>
                  )}
                  {Boolean(parsed.surgery_type) && (
                    <div className="bg-white rounded-lg p-3">
                      <div className="text-xs text-gray-400">手术类型</div>
                      <div className="font-medium">{surgeryLabels[String(parsed.surgery_type)] || String(parsed.surgery_type)}</div>
                    </div>
                  )}
                  {Boolean(parsed.surgery_date) && (
                    <div className="bg-white rounded-lg p-3">
                      <div className="text-xs text-gray-400">手术日期</div>
                      <div className="font-medium">{String(parsed.surgery_date)}</div>
                    </div>
                  )}
                  {Boolean(parsed.diagnosis) && (
                    <div className="bg-white rounded-lg p-3 col-span-2">
                      <div className="text-xs text-gray-400">诊断</div>
                      <div className="font-medium text-sm">{String(parsed.diagnosis)}</div>
                    </div>
                  )}
                </div>
              </div>

              <Button
                onClick={handleConfirmAndCreate}
                disabled={confirming}
                className="w-full bg-[#207454] hover:bg-[#185943] h-12 text-base"
              >
                {confirming ? <Loader2 className="w-4 h-4 animate-spin mr-2" /> : null}
                确认并创建康复档案
              </Button>

              <Button variant="ghost" onClick={handleReset} className="w-full text-sm">
                重新上传
              </Button>
            </div>
          )}

          <div className="bg-gray-50 rounded-lg p-3 text-xs text-gray-500 space-y-1">
            <p>此处仅导入姓名、手术类型和日期。医嘱请到档案中单独上传核对。</p>
            <p>文档文字可能发送到配置的模型服务，请只上传模拟资料。</p>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
