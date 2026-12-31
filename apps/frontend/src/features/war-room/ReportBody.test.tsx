import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import ReportBody from './ReportBody';

it('scrolls to a report section without changing the hash route', () => {
  const previousHash = window.location.hash;
  const originalScrollIntoView = HTMLElement.prototype.scrollIntoView;
  const scrollIntoView = vi.fn();
  HTMLElement.prototype.scrollIntoView = scrollIntoView;

  try {
    render(<ReportBody markdown={'## 11　赔率与综合判断\n\n市场判断\n\n## 12　赛后复盘\n\n复盘内容'} />);
    fireEvent.click(screen.getByRole('link', { name: '赔率与综合判断' }));

    expect(window.location.hash).toBe(previousHash);
    expect(scrollIntoView).toHaveBeenCalledWith({ behavior: 'smooth', block: 'start' });
  } finally {
    HTMLElement.prototype.scrollIntoView = originalScrollIntoView;
  }
});
