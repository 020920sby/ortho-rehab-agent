{/* 2026-06-01 重构：无患者时显示欢迎引导页，有患者时正常流程 */}
import { useState, useEffect, createContext, useContext, lazy, Suspense } from 'react';
import { Overview } from './components/Overview';
const AIAssistant = lazy(() => import('./components/AIAssistant').then(m => ({ default: m.AIAssistant })));
const Profile = lazy(() => import('./components/Profile').then(m => ({ default: m.Profile })));
const CheckIn = lazy(() => import('./components/CheckIn').then(m => ({ default: m.CheckIn })));
const Training = lazy(() => import('./components/Training').then(m => ({ default: m.Training })));
const ProgressDetail = lazy(() => import('./components/ProgressDetail').then(m => ({ default: m.ProgressDetail })));
const Medication = lazy(() => import('./components/Medication').then(m => ({ default: m.Medication })));
const FollowupPlanPage = lazy(() => import('./components/FollowupPlan').then(m => ({ default: m.FollowupPlanPage })));
const OrderRecordsPage = lazy(() => import('./components/OrderRecords').then(m => ({ default: m.OrderRecordsPage })));
import { NotificationSettings, PrivacySecurity, AboutHelp } from './components/SettingsPages';
import { AppNav } from './components/AppNav';
import { WelcomePage } from './components/WelcomePage';
import { Toaster } from './components/ui/sonner';
import { getPatient } from '../services/api';

export type PageType = 'overview' | 'ai' | 'profile' | 'checkin' | 'training' | 'progress-detail' | 'medication' | 'followup-plan' | 'order-records' | 'notification-settings' | 'privacy-security' | 'about-help';

interface PatientContextType {
  patientId: string;
  patientName: string;
  setPatientId: (id: string) => void;
  refreshPatient: () => void;
  clearPatient: () => void;
}

export const PatientContext = createContext<PatientContextType>({
  patientId: 'default',
  patientName: '',
  setPatientId: () => {},
  refreshPatient: () => {},
  clearPatient: () => {},
});

export function usePatient() {
  return useContext(PatientContext);
}

function getStoredPatientId(): string {
  if (document.querySelector('meta[name="offline-demo"]')) return sessionStorage.getItem('ortho_demo_id') || 'default';
  return localStorage.getItem('ortho_patient_id') || 'default';
}

export default function App() {
  const [currentPage, setCurrentPage] = useState<PageType>('overview');
  const [patientId, setPatientIdState] = useState(getStoredPatientId);
  const [patientName, setPatientName] = useState('');

  // 持久化 patientId
  useEffect(() => {
    if (document.querySelector('meta[name="offline-demo"]')) sessionStorage.setItem('ortho_demo_id', patientId);
    else localStorage.setItem('ortho_patient_id', patientId);
  }, [patientId]);

  // Ignore responses from a profile that is no longer open.
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    if (!patientId || patientId === 'default') return;
    let active = true;
    getPatient(patientId)
      .then(p => { if (active) setPatientName(p.name || ''); })
      .catch(() => { if (active) setPatientName(''); });
    return () => { active = false; };
  }, [patientId, revision]);

  const setPatientId = (id: string) => {
    setPatientIdState(id);
    setCurrentPage('overview');
  };

  const clearPatient = () => {
    setPatientIdState('default');
    setPatientName('');
    setCurrentPage('overview');
  };

  const refreshPatient = () => setRevision(n => n + 1);

  const handlePatientSelected = (id: string, name: string) => {
    setPatientIdState(id);
    setPatientName(name || '');
    setCurrentPage('overview');
  };

  // ── 无患者选中 → 欢迎引导页 ──────────────────

  const [origin, setOrigin] = useState<PageType>('overview');
  const navigateFrom = (page: PageType) => (destination: PageType) => {
    setOrigin(page);
    setCurrentPage(destination);
  };

  if (patientId === 'default') {
    return (
      <PatientContext.Provider value={{ patientId, patientName, setPatientId, refreshPatient, clearPatient }}>
        <WelcomePage onPatientSelected={handlePatientSelected} />
        <Toaster />
      </PatientContext.Provider>
    );
  }

  // ── 有患者选中 → 正常应用流程 ────────────────

  const renderPage = () => {
    switch (currentPage) {
      case 'overview':
        return <Overview onNavigate={navigateFrom('overview')} />;
      case 'ai':
        return <AIAssistant />;
      case 'profile':
        return <Profile onNavigate={navigateFrom('profile')} />;
      case 'checkin':
        return <CheckIn onBack={() => setCurrentPage('overview')} />;
      case 'training':
        return <Training onBack={() => setCurrentPage('overview')} />;
      case 'progress-detail':
        return <ProgressDetail onBack={() => setCurrentPage('overview')} />;
      case 'medication':
        return <Medication onBack={() => setCurrentPage('overview')} />;
      case 'followup-plan':
        return <FollowupPlanPage onBack={() => setCurrentPage(origin)} />;
      case 'order-records':
        return <OrderRecordsPage onBack={() => setCurrentPage(origin)} />;
      case 'notification-settings':
        return <NotificationSettings onBack={() => setCurrentPage('profile')} />;
      case 'privacy-security':
        return <PrivacySecurity onBack={() => setCurrentPage('profile')} />;
      case 'about-help':
        return <AboutHelp onBack={() => setCurrentPage('profile')} />;
      default:
        return <Overview onNavigate={navigateFrom('overview')} />;
    }
  };

  const showNav = ['overview', 'ai', 'profile'].includes(currentPage);

  return (
    <PatientContext.Provider value={{ patientId, patientName, setPatientId, refreshPatient, clearPatient }}>
      <div className={`frame ${showNav ? 'has-nav' : ''}`}>
        {showNav && <AppNav currentPage={currentPage} onPageChange={setCurrentPage} />}
        <main key={`${patientId}-${currentPage}`} className={`screen screen-${currentPage}`}>
          <Suspense fallback={<div className="loading" role="status">加载中…</div>}>
            {renderPage()}
          </Suspense>
        </main>
        <Toaster />
      </div>
    </PatientContext.Provider>
  );
}
