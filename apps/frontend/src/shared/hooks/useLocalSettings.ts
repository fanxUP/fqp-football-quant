import { useState } from 'react';

const STORAGE_KEY = 'fqp-settings';

function load(): { dailyBudget?: number; pinEnabled?: boolean; pinCode?: string } {
  try {
    const value = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? '{}');
    if (value && typeof value === 'object' && !Array.isArray(value)) return value;
  } catch {
    // Ignore corrupt settings without writing on page load.
  }
  return {};
}

export function useLocalSettings() {
  const [saved, setSaved] = useState(load);
  function update(changes: ReturnType<typeof load>) {
    const next = { ...load(), ...changes };
    localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
    setSaved(next);
  }
  return {
    settings: { dailyBudget: saved.dailyBudget ?? 500, hasPin: Boolean(saved.pinEnabled || saved.pinCode) },
    setBudget: (dailyBudget: number) => update({ dailyBudget }),
    clearPin: () => update({ pinEnabled: false, pinCode: '' }),
    resetSettings: () => {
      localStorage.removeItem(STORAGE_KEY);
      setSaved({});
    },
  };
}
