import type { MouseEvent, ReactNode } from 'react';

type Props = {
  official: number;
  review?: boolean;
  children?: ReactNode;
  className?: string;
};

// Keep the source list intact and reuse only the room opened by this page.
let room: Window | null = null;

function openRoom(event: MouseEvent<HTMLAnchorElement>) {
  if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey ||
      event.shiftKey || event.altKey) return;
  const href = event.currentTarget.href;
  try {
    if (room && !room.closed && room.location.origin === location.origin &&
        room.location.pathname === location.pathname && /^#\/war-room(?:[/?]|$)/.test(room.location.hash)) {
      room.location.assign(href);
      room.focus();
      event.preventDefault();
      return;
    }
  } catch {
    // The user may have navigated the tab to a different origin.
  }
  room = window.open('about:blank', '_blank');
  if (!room) return;
  room.opener = null;
  room.location.replace(href);
  event.preventDefault();
}

export default function RoomLink({ official, review, children, className }: Props) {
  return <a className={className} target="_blank" rel="noopener"
    onClick={openRoom} title="在独立标签页打开作战室，再次点击复用该页" href={`#/war-room/${official}${review ? '?section=review' : ''}`}>
    {children ?? (review ? '查看赛后复盘' : '进入作战室')}
  </a>;
}
