import { useState, useEffect, useCallback } from 'react';
import { FileText, ChevronLeft, ChevronRight, Loader2 } from 'lucide-react';
import { OrderReview } from './OrderReview';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from './ui/dialog';
import { toast } from 'sonner';
import { usePatient } from '../App';
import { getOrderRecords, getOrderDetail, confirmOrder, OrderRecord, OrderDetail } from '../../services/api';

interface OrderRecordsProps {
  onBack: () => void;
}

export function OrderRecordsPage({ onBack }: OrderRecordsProps) {
  const { patientId } = usePatient();
  const [orders, setOrders] = useState<OrderRecord[]>([]);
  const [failed, setFailed] = useState(false);
  const [loading, setLoading] = useState(true);
  const [selectedOrder, setSelectedOrder] = useState<OrderDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [showDetail, setShowDetail] = useState(false);
  const [confirming, setConfirming] = useState(false);

  const fetchOrders = useCallback(async () => {
    setLoading(true);
    setFailed(false);
    try {
      const data = await getOrderRecords(patientId);
      setOrders(data || []);
    } catch {
      setFailed(true);
    } finally {
      setLoading(false);
    }
  }, [patientId]);

  useEffect(() => {
    fetchOrders();
  }, [fetchOrders]);

  const handleViewDetail = async (orderId: number) => {
    setSelectedOrder(null);
    setDetailLoading(true);
    setShowDetail(true);
    try {
      const detail = await getOrderDetail(patientId, orderId);
      setSelectedOrder(detail);
    } catch {
      setShowDetail(false);
      toast.error('加载详情失败');
    } finally {
      setDetailLoading(false);
    }
  };

  const handleConfirm = async () => {
    if (!selectedOrder) return;
    setConfirming(true);
    try {
      const updated = await confirmOrder(patientId, selectedOrder.id, 'patient_portal');
      setSelectedOrder({ ...selectedOrder, ...updated });
      toast.success('解析结果已核对，请查看最新计划状态');
      fetchOrders();
    } catch {
      toast.error('确认失败，请稍后重试');
    } finally {
      setConfirming(false);
    }
  };

  if (loading) {
    return (
      <div className="min-h-screen bg-gray-50 flex items-center justify-center">
        <Loader2 className="w-8 h-8 text-[color:var(--green)] animate-spin" />
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-gray-50 pb-24">
      {/* Header */}
      <div className="bg-white px-4 py-4 flex items-center gap-3 shadow-sm sticky top-0 z-10">
        <button aria-label="返回上一页" onClick={onBack} className="min-h-[44px] min-w-[44px] flex items-center justify-center">
          <ChevronLeft className="w-6 h-6 text-gray-600" />
        </button>
        <div>
          <h1 className="font-semibold text-lg">医嘱记录</h1>
          <p className="text-xs text-gray-500">{orders.length} 条记录</p>
        </div>
      </div>

      <div className="px-4 pt-4">
        {failed ? <div className="retry" role="alert">医嘱记录加载失败
          <button onClick={fetchOrders}>重试</button></div> : orders.length === 0 ? (
          <div className="bg-white rounded-2xl p-8 text-center shadow-sm">
            <FileText className="w-12 h-12 text-gray-300 mx-auto mb-4" />
            <p className="text-gray-500 mb-2">暂无医嘱记录</p>
            <p className="text-sm text-gray-400">上传出院小结或手术记录后，解析结果将自动保存在此</p>
          </div>
        ) : (
          <div className="space-y-3">
            {orders.map((order) => (
              <button key={order.id}
                onClick={() => handleViewDetail(order.id)}
                className="w-full bg-white rounded-2xl p-4 shadow-sm flex items-center gap-3 hover:bg-gray-50 transition-colors text-left">
                <div className="w-10 h-10 bg-blue-50 rounded-full flex items-center justify-center flex-shrink-0">
                  <FileText className="w-5 h-5 text-[color:var(--green)]" />
                </div>
                <div className="flex-1 min-w-0">
                  <div className="font-medium text-sm truncate">{order.filename}</div>
                  <div className="text-xs text-gray-400 mt-0.5">
                    {order.created_at?.slice(0, 10)} · {order.source_type === 'ocr' ? 'OCR识别' : '上传'}
                    {' · '}
                    <span className={order.confirmed ? 'text-green-600' : 'text-yellow-600'}>
                      {order.confirmed ? '已确认' : '未确认'}
                    </span>
                  </div>
                </div>
                <ChevronRight className="w-5 h-5 text-gray-400 flex-shrink-0" />
              </button>
            ))}
          </div>
        )}
      </div>

      {/* Detail Dialog */}
      <Dialog open={showDetail} onOpenChange={setShowDetail}>
        <DialogContent className="max-w-md max-h-[80vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <FileText className="w-5 h-5 text-[color:var(--green)]" />医嘱详情
            </DialogTitle>
          </DialogHeader>

          {detailLoading ? (
            <div className="flex justify-center py-8">
              <Loader2 className="w-6 h-6 text-[color:var(--green)] animate-spin" />
            </div>
          ) : selectedOrder ? (
            <div className="space-y-4 pt-2">
              <div className="text-sm text-gray-500">
                <span className="font-medium">文件名：</span>{selectedOrder.filename}
              </div>
              <div className="text-sm text-gray-500">
                <span className="font-medium">上传时间：</span>{selectedOrder.created_at}
              </div>

              <OrderReview parsed={selectedOrder.parsed_data} preview={selectedOrder.raw_text_preview}
                confirmed={selectedOrder.confirmed} busy={confirming} onConfirm={handleConfirm}/>
            </div>
          ) : null}
        </DialogContent>
      </Dialog>
    </div>
  );
}
