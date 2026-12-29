import { LayoutDashboard, MessagesSquare, UserRound, ArrowLeftRight } from 'lucide-react';
import { PageType, usePatient } from '../App';
import { Brand } from './Brand';

interface NavProps {
  currentPage: PageType;
  onPageChange: (page: PageType) => void;
}

const links = [
  { id: 'overview', label: '今日总览', icon: LayoutDashboard },
  { id: 'ai', label: 'AI 康复管家', icon: MessagesSquare },
  { id: 'profile', label: '我的档案', icon: UserRound },
] as const;

export function AppNav({ currentPage, onPageChange }: NavProps) {
  const { clearPatient } = usePatient();
  return (
    <header className="app-header">
      <div className="header-inner">
        <button onClick={() => onPageChange('overview')}><Brand /></button>
        <nav aria-label="主要页面">
          {links.map(({ id, label, icon: Icon }) => (
            <button key={id} onClick={() => onPageChange(id)} aria-current={currentPage === id ? 'page' : undefined}>
              <Icon size={19} />{label}
            </button>
          ))}
        </nav>
        <button className="switch" onClick={clearPatient}><ArrowLeftRight size={16} />切换档案</button>
      </div>
    </header>
  );
}
