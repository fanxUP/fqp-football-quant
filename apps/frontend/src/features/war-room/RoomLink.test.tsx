import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import RoomLink from './RoomLink';

afterEach(() => { vi.restoreAllMocks(); });

it('reuses only the dedicated room, detaches its opener and respects modified clicks', () => {
  const tab = {
    location: { origin: location.origin, pathname: location.pathname, hash: '#/war-room/1',
      replace: vi.fn(), assign: vi.fn() },
    focus: vi.fn(), opener: window as Window | null, closed: false,
  };
  const open = vi.spyOn(window, 'open').mockReturnValue(tab as unknown as Window);
  render(<><RoomLink official={1}/><RoomLink official={2} review/></>);
  const [first, second] = screen.getAllByRole('link');
  fireEvent.click(first);
  expect(tab.opener).toBeNull();
  expect(tab.location.replace).toHaveBeenCalledWith((first as HTMLAnchorElement).href);
  fireEvent.click(second);
  expect(tab.location.assign).toHaveBeenCalledWith(expect.stringMatching(/#\/war-room\/2\?section=review$/));
  expect(tab.focus).toHaveBeenCalledOnce();
  fireEvent.click(second, {metaKey:true});
  expect(tab.location.assign).toHaveBeenCalledOnce();
  expect(open).toHaveBeenCalledOnce();
  tab.location.hash = '#/reports';
  fireEvent.click(first);
  expect(open).toHaveBeenCalledTimes(2);
  tab.closed = true;
});
