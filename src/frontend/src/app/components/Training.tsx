{/* 2026-05-03 修复：训练计划页面 - 计时模式、跳过原因、exercise-log API、toast通知 */}
import { useState, useEffect, useCallback } from 'react';
import { Button } from './ui/button';
import { Progress } from './ui/progress';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from './ui/dialog';
import { Check, Clock, Repeat, AlertTriangle, ArrowLeft, Loader2, Play, Pause, SkipForward } from 'lucide-react';
import { toast } from 'sonner';
import { usePatient } from '../App';
import { getExercises, completeExercise as completeExerciseApi, logExercise } from '../../services/api';

interface Exercise {
  id: string;
  name: string;
  duration: string;
  sets: string;
  keyPoints: string;
  warning: string;
  completed: boolean;
  exercise_key?: string;
}

interface TrainingProps {
  onBack: () => void;
}

function parseDurationSeconds(duration: string): number {
  const match = duration.trim().match(/^(\d+(?:\.\d+)?)\s*(分钟|分|秒|min|s)$/i);
  if (!match) return 0;
  const seconds = Number(match[1]) * (/^(秒|s)$/i.test(match[2]) ? 1 : 60);
  return Number.isSafeInteger(seconds) ? seconds : 0;
}

export function Training({ onBack }: TrainingProps) {
  const { patientId } = usePatient();
  const [exercises, setExercises] = useState<Exercise[]>([]);
  const [loading, setLoading] = useState(true);
  const [completing, setCompleting] = useState<string | null>(null);
  const [blocked, setBlocked] = useState(false);
  const [blockedReason, setBlockedReason] = useState('');
  const [executionStatus, setExecutionStatus] = useState('missing');
  const [planId, setPlanId] = useState<number | null>(null);
  const [planVersion, setPlanVersion] = useState<number | null>(null);

  // 2026-05-03 修复：计时器模式
  const [timerExercise, setTimerExercise] = useState<Exercise | null>(null);
  const [timerSeconds, setTimerSeconds] = useState(0);
  const [timerRunning, setTimerRunning] = useState(false);

  // 2026-05-03 修复：跳过原因对话框
  const [skipDialogOpen, setSkipDialogOpen] = useState(false);
  const [skipExerciseId, setSkipExerciseId] = useState<string | null>(null);
  const [skipReason, setSkipReason] = useState('');

  const fetchExercises = useCallback(async () => {
    try {
      setLoading(true);
      const data = await getExercises(patientId);
      setExercises(data.exercises || []);
      setBlocked(Boolean(data.blocked));
      setBlockedReason(data.reason || '');
      setExecutionStatus(data.execution_status || 'missing');
      setPlanId(data.plan_id ?? null);
      setPlanVersion(data.plan_version ?? null);
    } catch {
      // Never invent a training list when the API fails.
      setExercises([]);
      setBlocked(true);
      setBlockedReason('加载训练计划失败，请检查网络后重试');
      setExecutionStatus('error');
    } finally {
      setLoading(false);
    }
  }, [patientId]);

  useEffect(() => {
    fetchExercises();
  }, [fetchExercises]);

  // The timer is a convenience. Only an explicit confirmation writes a record.
  useEffect(() => {
    if (!timerRunning || timerSeconds <= 0) return;
    const timer = setTimeout(() => {
      setTimerSeconds(timerSeconds - 1);
      if (timerSeconds === 1) setTimerRunning(false);
    }, 1000);
    return () => clearTimeout(timer);
  }, [timerRunning, timerSeconds]);

  const startTimer = (exercise: Exercise) => {
    const seconds = parseDurationSeconds(exercise.duration);
    setTimerExercise(exercise);
    setTimerSeconds(seconds);
    setTimerRunning(seconds > 0);
  };

  const stopTimer = () => {
    setTimerExercise(null);
    setTimerRunning(false);
    setTimerSeconds(0);
  };

  const handleCompleteExercise = async (id: string) => {
    const ex = exercises.find((e) => e.id === id);
    const name = ex?.name || '';
    try {
      setCompleting(id);
      const versionMeta = {
        plan_id: planId,
        plan_version: planVersion,
        exercise_key: exercises.find((e) => e.id === id)?.exercise_key,
      };
      await completeExerciseApi(patientId, id, versionMeta);
      setExercises((prev) => prev.map((e) => (e.id === id ? { ...e, completed: true } : e)));
      toast.success(`✅ 已完成：${name}`);
      setTimerExercise(null);
      setTimerRunning(false);
    } catch {
      stopTimer();
      await fetchExercises();
      toast.error('记录未确认，已重新核对计划状态');
    } finally {
      setCompleting(null);
    }
  };

  const handleSkip = async () => {
    if (!skipExerciseId) return;
    const ex = exercises.find((e) => e.id === skipExerciseId);
    const name = ex?.name || '';
    try {
      setCompleting(skipExerciseId);
      await logExercise(patientId, {
        exercise_id: skipExerciseId,
        exercise_name: name,
        completed: false,
        skipped_reason: skipReason || '未说明',
        plan_id: planId,
        plan_version: planVersion,
        exercise_key: exercises.find((e) => e.id === skipExerciseId)?.exercise_key,
      });
      setSkipDialogOpen(false);
      setSkipReason('');
      setSkipExerciseId(null);
      toast.info(`已跳过：${name}`);
    } catch {
      setSkipDialogOpen(false);
      await fetchExercises();
      toast.error('记录未确认，已重新核对计划状态');
    } finally {
      setCompleting(null);
    }
  };

  const openSkipDialog = (id: string) => {
    setSkipExerciseId(id);
    setSkipReason('');
    setSkipDialogOpen(true);
  };

  const formatTime = (s: number) => {
    const m = Math.floor(s / 60);
    const sec = s % 60;
    return `${m}:${sec.toString().padStart(2, '0')}`;
  };

  const completedCount = exercises.filter((e) => e.completed).length;
  const totalCount = exercises.length;
  const progressPercent = totalCount > 0 ? (completedCount / totalCount) * 100 : 0;
  const allCompleted = completedCount === totalCount && totalCount > 0;

  if (loading) {
    return (
      <div className="min-h-screen bg-gray-50 flex items-center justify-center">
        <Loader2 className="w-8 h-8 text-[color:var(--green)] animate-spin" />
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-gray-50">
      {/* Timer Overlay */}
      <Dialog open={!!timerExercise} onOpenChange={open => { if (!open) stopTimer(); }}>
        <DialogContent className="sm:max-w-sm text-center">
          <DialogHeader><DialogTitle>{timerExercise?.name}</DialogTitle></DialogHeader>
          <p className="text-sm">{timerExercise?.keyPoints}</p>
          <p className="text-sm text-amber-800">{timerExercise?.warning}</p>
          {timerSeconds > 0 ? <>
            <div className="text-6xl text-primary font-mono">{formatTime(timerSeconds)}</div>
            <Button variant="outline" onClick={() => setTimerRunning(!timerRunning)}>
              {timerRunning ? <><Pause />暂停</> : <><Play />继续</>}
            </Button>
          </> : <>
            <p>请按实际情况确认。退出不会登记完成。</p>
            <Button disabled={!!completing} onClick={() => timerExercise && handleCompleteExercise(timerExercise.id)}>
              确认已完成
            </Button>
          </>}
          <Button variant="ghost" onClick={stopTimer}>退出</Button>
        </DialogContent>
      </Dialog>

      {/* Skip Reason Dialog */}
      <Dialog open={skipDialogOpen} onOpenChange={setSkipDialogOpen}>
        <DialogContent className="sm:max-w-sm rounded-2xl">
          <DialogHeader>
            <DialogTitle>跳过训练</DialogTitle>
          </DialogHeader>
          <div className="space-y-3 py-4">
            <p className="text-sm text-gray-600">请选择跳过原因：</p>
            {['疼痛不适', '疲劳无力', '时间不足', '其他原因'].map((reason) => (
              <button key={reason}
                onClick={() => setSkipReason(reason)}
                className={`w-full text-left px-4 py-3 rounded-xl border text-sm transition-colors ${
                  skipReason === reason ? 'border-[var(--green)] bg-blue-50 text-[color:var(--green)]' : 'border-gray-200 hover:border-gray-300'
                }`}>
                {reason}
              </button>
            ))}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setSkipDialogOpen(false)} className="flex-1">取消</Button>
            <Button onClick={handleSkip} className="flex-1 bg-[var(--green)]"
              disabled={!skipReason || completing === skipExerciseId}>
              {completing === skipExerciseId ? <Loader2 className="w-4 h-4 animate-spin" /> : '确认跳过'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Header */}
      <div className="bg-white px-4 py-6 shadow-sm sticky top-0 z-10">
        <button onClick={onBack}
          className="flex items-center gap-2 mb-3 text-gray-600 hover:text-gray-900 min-h-[44px]">
          <ArrowLeft className="w-5 h-5" /><span>返回</span>
        </button>
        <div className="flex items-start justify-between mb-2">
          <div>
            <h1 className="font-semibold text-xl mb-1">今日康复训练</h1>
            <p className="text-sm text-gray-600">{executionStatus === 'allowed_with_monitoring' ? '请留意身体变化，按复核意见执行。' : '按实际情况记录，计时结束后需手动确认。'}</p>
          </div>
        </div>
        {!blocked && <div className="mt-4">
          <div className="flex justify-between items-center mb-2">
            <span className="text-sm text-gray-600">已完成 {completedCount}/{totalCount} 项</span>
          </div>
          <Progress value={progressPercent} className="h-2" />
        </div>}
      </div>

      {/* Exercise List */}
      <div className="px-4 pt-6 pb-24 space-y-3">
        {blocked && (
          <div className="bg-red-50 border border-red-200 rounded-2xl p-5">
            <div className="flex items-start gap-2">
              <AlertTriangle className="w-5 h-5 text-red-600 flex-shrink-0 mt-0.5" />
              <div>
                <p className="font-semibold text-red-800">当前计划不可执行</p>
                <p className="text-sm text-red-700 mt-1">{blockedReason}</p>
                <p className="text-xs text-red-500 mt-2">
                  {executionStatus === 'blocked_emergency' ? '请立即就医或拨打 120。平台未通知医生。' : '请返回总览核对评估状态。'}
                </p>
              </div>
            </div>
          </div>
        )}
        {!blocked && exercises.map((exercise, index) => (
          <div key={exercise.id}
            className={`bg-white rounded-2xl p-4 shadow-sm transition-opacity ${exercise.completed ? 'opacity-60' : ''}`}
          >
            <div className="flex items-start gap-3">
              <div className="flex-shrink-0 pt-1">
                {exercise.completed ? (
                  <div className="w-6 h-6 bg-[#207454] rounded-full flex items-center justify-center">
                    <Check className="w-4 h-4 text-white" />
                  </div>
                ) : (
                  <div className="w-6 h-6 border-2 border-gray-300 rounded-full flex items-center justify-center">
                    <span className="text-xs text-gray-500">{index + 1}</span>
                  </div>
                )}
              </div>
              <div className="flex-1">
                <div className="flex items-start justify-between mb-2">
                  <h3 className={`font-semibold ${exercise.completed ? 'line-through' : ''}`}>{exercise.name}</h3>
                  {exercise.completed && (
                    <span className="text-xs text-[#207454] bg-green-50 px-2 py-1 rounded">已完成</span>
                  )}
                </div>
                <div className="flex items-center gap-3 text-sm text-gray-600 mb-2">
                  <span className="flex items-center gap-1"><Clock className="w-4 h-4" />{exercise.duration}</span>
                  <span className="flex items-center gap-1"><Repeat className="w-4 h-4" />{exercise.sets}</span>
                </div>
                <div className="text-sm text-gray-700 mb-2">
                  <span className="font-medium">动作要点：</span>{exercise.keyPoints}
                </div>
                <div className="flex items-start gap-2 bg-yellow-50 border border-yellow-200 rounded-lg p-2 mb-3">
                  <AlertTriangle className="w-4 h-4 text-yellow-600 flex-shrink-0 mt-0.5" />
                  <span className="text-xs text-gray-700">{exercise.warning}</span>
                </div>
                {!exercise.completed && (
                  <div className="flex gap-2">
                    {/* 2026-05-03 修复：开始训练按钮 → 计时模式 */}
                    <Button
                      onClick={() => startTimer(exercise)}
                      disabled={completing === exercise.id || timerExercise !== null}
                      className="flex-1 bg-[var(--green)] hover:bg-[var(--deep)] min-h-[44px]"
                    >
                      <Play className="w-4 h-4 mr-1" />{parseDurationSeconds(exercise.duration) ? '开始计时' : '登记完成'}
                    </Button>
                    {/* 2026-05-03 修复：跳过训练按钮 */}
                    <Button
                      variant="outline"
                      aria-label="跳过训练"
                      onClick={() => openSkipDialog(exercise.id)}
                      disabled={completing === exercise.id || timerExercise !== null}
                      className="min-h-[44px]"
                    >
                      <SkipForward className="w-4 h-4" />
                    </Button>
                  </div>
                )}
              </div>
            </div>
          </div>
        ))}
      </div>

      <div className="fixed bottom-0 left-0 right-0 bg-white border-t border-gray-200 p-4">
        <Button onClick={onBack} className="w-full h-12 text-base">
          {allCompleted ? '已全部记录，返回总览' : '返回总览'}
        </Button>
      </div>
    </div>
  );
}
