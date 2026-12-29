import { OrderReview } from './OrderReview';
import { useState, useRef } from 'react';
import { Upload, FileText, Loader2, AlertCircle } from 'lucide-react';
import { Button } from './ui/button';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogTrigger } from './ui/dialog';
import { uploadOrder, confirmOrder } from '../../services/api';
import { usePatient } from '../App';
import { toast } from 'sonner';

interface UploadResult {
  filename: string;
  raw_text_preview: string;
  parsed: Record<string, unknown>;
  error: string;
  record_id?: number | null;
  confirmation_status?: 'confirmed' | 'unconfirmed' | 'not_stored';
  requires_confirmation?: boolean;
}

export function OrderUpload() {
  const { patientId } = usePatient();
  const [open, setOpen] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [result, setResult] = useState<UploadResult | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0];
    if (f) {
      const ext = f.name.split('.').pop()?.toLowerCase();
      const allowed = ['pdf', 'docx', 'txt', 'md', 'jpg', 'jpeg', 'png'];
      if (!allowed.includes(ext || '')) {
        toast.error(`不支持的文件类型 .${ext}，支持：${allowed.join(', ')}`);
        return;
      }
      if (f.size > 20 * 1024 * 1024) {
        toast.error('文件大小不能超过 20MB');
        return;
      }
      setFile(f);
      setResult(null);
    }
  };

  const handleUpload = async () => {
    if (!file) return;
    setUploading(true);
    try {
      const data = await uploadOrder(file, patientId);
      setResult(data);
      setConfirmed(data.confirmation_status === 'confirmed');
      if (data.error) {
        toast.error(data.error);
      } else if (data.parsed?.surgery_type) {
        toast.success(`解析成功：${data.parsed.surgery_type}手术医嘱已识别`);
      } else {
        toast.success('文件已上传解析，请查看结果');
      }
    } catch {
      toast.error('上传失败，请检查网络连接后重试');
    } finally {
      setUploading(false);
    }
  };

  const handleReset = () => {
    setFile(null);
    setResult(null);
    setConfirmed(false);
    if (fileInputRef.current) {
      fileInputRef.current.value = '';
    }
  };

  const handleConfirm = async () => {
    if (!result?.record_id) return;
    setConfirming(true);
    try {
      await confirmOrder(patientId, result.record_id, 'patient_portal');
      setConfirmed(true);
      toast.success('解析结果已核对，请查看最新计划状态');
    } catch {
      toast.error('确认失败，请稍后重试');
    } finally {
      setConfirming(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <button disabled={!!document.querySelector('meta[name="offline-demo"]')} className="w-full flex items-center gap-4 px-5 py-4 hover:bg-gray-50 transition-colors min-h-[60px]">
          <div className="flex-shrink-0 w-10 h-10 bg-blue-50 rounded-full flex items-center justify-center">
            <Upload className="w-5 h-5 text-[color:var(--green)]" />
          </div>
          <div className="flex-1 text-left">
            <div className="font-medium text-sm mb-1">上传医嘱</div>
            <div className="text-xs text-gray-500">拍照或上传PDF/DOCX自动解析</div>
          </div>
        </button>
      </DialogTrigger>

      <DialogContent className="max-w-md max-h-[80vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <FileText className="w-5 h-5 text-[color:var(--green)]" />
            上传医嘱文档
          </DialogTitle>
        </DialogHeader>

        <div className="space-y-4 pt-2">
          {/* 文件选择区 */}
          <div
            className="border-2 border-dashed border-gray-300 rounded-xl p-6 text-center cursor-pointer hover:border-[var(--green)] transition-colors"
            onClick={() => fileInputRef.current?.click()}
          >
            <input
              ref={fileInputRef}
              type="file"
              accept=".pdf,.docx,.txt,.md,.jpg,.jpeg,.png"
              onChange={handleFileChange}
              className="hidden"
            />
            {file ? (
              <div className="space-y-2">
                <FileText className="w-10 h-10 text-[color:var(--green)] mx-auto" />
                <p className="text-sm font-medium text-gray-700">{file.name}</p>
                <p className="text-xs text-gray-500">{(file.size / 1024).toFixed(0)} KB</p>
              </div>
            ) : (
              <div className="space-y-2">
                <Upload className="w-10 h-10 text-gray-400 mx-auto" />
                <p className="text-sm text-gray-600">点击选择文件</p>
                <p className="text-xs text-gray-400">支持 PDF、Word、图片、文本</p>
              </div>
            )}
          </div>

          {/* 操作按钮 */}
          <div className="flex gap-2">
            <Button
              onClick={handleUpload}
              disabled={!file || uploading}
              className="flex-1 bg-[var(--green)] hover:bg-[var(--deep)]"
            >
              {uploading ? (
                <><Loader2 className="w-4 h-4 animate-spin mr-2" />解析中...</>
              ) : (
                '开始解析'
              )}
            </Button>
            {file && (
              <Button variant="outline" onClick={handleReset} disabled={uploading}>
                重置
              </Button>
            )}
          </div>

          {/* 解析结果 */}
          {result && !result.error && (
            <OrderReview parsed={result.parsed} preview={result.raw_text_preview}
              confirmed={confirmed} busy={confirming} onConfirm={result.record_id ? handleConfirm : undefined}/>
          )}

          {/* 错误提示 */}
          {result?.error && (
            <div className="bg-red-50 rounded-xl p-4 flex items-start gap-2">
              <AlertCircle className="w-4 h-4 text-red-500 mt-0.5 flex-shrink-0" />
              <div className="text-sm text-red-700">{result.error}</div>
            </div>
          )}

          {/* 使用说明 */}
          <div className="bg-gray-50 rounded-lg p-3 text-xs text-gray-500 space-y-1">
            <p>📋 <strong>支持格式：</strong>PDF、Word(.docx)、文本(.txt/.md)、图片(.jpg/.png)</p>
            <p>🔍 系统将自动识别手术类型、日期、用药方案和康复指导</p>
            <p>文档文字可能发送到配置的模型服务，请只上传模拟资料。</p>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
