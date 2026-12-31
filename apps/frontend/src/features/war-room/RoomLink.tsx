import type { ReactNode } from 'react';

type Props = {
  official: number;
  review?: boolean;
  children?: ReactNode;
  className?: string;
};

export default function RoomLink({ official, review, children, className }: Props) {
  return <a className={className} target="_blank" rel="noopener"
    title="在新标签页打开作战室" href={`#/war-room/${official}${review ? '?section=review' : ''}`}>
    {children ?? (review ? '查看赛后复盘' : '进入作战室')}
  </a>;
}
