import PageHeader from '../shared/components/PageHeader';
import LocalSettingsPanel from './settings/LocalSettingsPanel';
import PasswordChangePanel from './settings/PasswordChangePanel';

export default function SettingsPage() {
  return (
    <div className="settings-page">
      <PageHeader
        title="系统设置"
        subtitle="预算只在本机生效，修改登录密码会影响整个账户。"
      />
      <LocalSettingsPanel />
      <PasswordChangePanel />
    </div>
  );
}
