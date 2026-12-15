import { useState } from 'react';
import Card from '../../shared/components/Card';
import { toast } from '../../shared/components/Toast';
import { useLocalSettings } from '../../shared/hooks/useLocalSettings';

export default function LocalSettingsPanel() {
  const { settings, setBudget, clearPin, resetSettings } = useLocalSettings();
  const [draft, setDraft] = useState<string | null>(null);
  const invalid = draft !== null && (!draft.trim() || !Number.isFinite(Number(draft)) || Number(draft) < 0);
  const reset = () => {
    setDraft(null);
    resetSettings();
    toast.warning('本地业务设置已恢复默认');
  };

  return (
    <section className="local-settings-panel" aria-labelledby="local-settings-title">
      <div className="local-settings-heading">
        <h2 id="local-settings-title">本地业务设置</h2>
        <p>更改自动保存在当前浏览器，换设备后不会同步。</p>
      </div>
      <div className="local-settings-grid budget-settings">
        <Card title="今日概览的预算">
          <label className="fqp-label" htmlFor="daily-budget">每日预算（元）</label>
          <input id="daily-budget" className="fqp-input" type="number" min="0" step="any"
            value={draft ?? settings.dailyBudget} aria-invalid={invalid} aria-describedby="budget-help"
            onChange={(event) => {
              const { value, valueAsNumber } = event.target;
              setDraft(value);
              if (Number.isFinite(valueAsNumber) && valueAsNumber >= 0) setBudget(valueAsNumber);
            }} />
          <p id="budget-help" className="settings-help" role="status">{invalid
            ? `请输入 0 或更大的金额。当前仍使用 ${settings.dailyBudget} 元。`
            : '用于对照 AI 今日模拟投入，不限制实际支出或票单录入。'}</p>
          {settings.hasPin ? <div>
            <p className="settings-help">旧版 PIN 保存在浏览器中，无法锁定账户。请使用下方的修改密码功能管理登录密码。</p>
            <button className="fqp-btn" type="button" onClick={() => {
              clearPin();
            }}>清除本机旧 PIN</button>
          </div> : null}
        </Card>
      </div>
      <div className="local-settings-actions">
        <button type="button" className="fqp-btn fqp-btn-danger" onClick={reset}>恢复业务设置默认值</button>
      </div>
    </section>
  );
}
