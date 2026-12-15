import { useMemo } from 'react';
import type { EChartsOption } from 'echarts';
import { useTheme } from '../app/ThemeContext';
import type { BettingResultTrendPoint } from '../core/types';
import ChartCard from '../shared/components/ChartCard';
import { applyChartTheme, CHART_COLORS } from './chartTheme';

interface ProfitLossTrendChartProps {
  data: BettingResultTrendPoint[];
  updatedAt?: string;
}

function symmetricAmountLimit(data: BettingResultTrendPoint[]): number {
  const peak = Math.max(
    0,
    ...data.flatMap((point) => [
      Math.abs(point.meDailyProfitLoss),
      Math.abs(point.agentDailyProfitLoss),
      Math.abs(point.meCumulativeProfitLoss),
      Math.abs(point.agentCumulativeProfitLoss),
    ]),
  );
  if (peak === 0) return 10;
  const magnitude = 10 ** Math.floor(Math.log10(peak));
  const step = magnitude / 2;
  return Math.ceil((peak * 1.1) / step) * step;
}

export function buildProfitLossTrendOption(
  data: BettingResultTrendPoint[],
): Record<string, unknown> {
  const amountLimit = symmetricAmountLimit(data);
  const zeroLine = {
    silent: true,
    symbol: 'none',
    label: {
      show: true,
      formatter: '0 元',
      position: 'insideEndTop',
      color: CHART_COLORS.textMuted,
    },
    lineStyle: { color: CHART_COLORS.zeroRef, width: 1.5, type: 'solid' },
    data: [{ yAxis: 0 }],
  };

  return applyChartTheme({
    tooltip: {
      trigger: 'axis',
      valueFormatter: (value: number) => `¥${Number(value).toFixed(2)}`,
    },
    legend: {
      type: 'plain',
      itemWidth: 16,
      itemHeight: 10,
      textStyle: { color: CHART_COLORS.text, fontSize: 12 },
      formatter: (name: string) => name.replace('智能代理', 'AI ').replace('我的', '我 ').replace('盈亏', ''),
      top: 0,
      left: 0,
      right: 0,
      data: ['我的当日盈亏', '智能代理当日盈亏', '我的累计盈亏', '智能代理累计盈亏'],
    },
    grid: { left: 18, right: 24, top: 74, bottom: 24, containLabel: true },
    xAxis: {
      type: 'category',
      boundaryGap: true,
      data: data.map((point) => point.date),
      axisLabel: {
        formatter: (value: string) => value.slice(5),
        hideOverlap: true,
        color: CHART_COLORS.textMuted,
      },
    },
    yAxis: {
      type: 'value',
      name: '金额（元）',
      min: -amountLimit,
      max: amountLimit,
      axisLabel: { color: CHART_COLORS.textMuted, formatter: (value: number) => `¥${Number(value.toFixed(2))}` },
      splitLine: { lineStyle: { color: CHART_COLORS.gridLine } },
      splitNumber: 6,
    },
    series: [
      {
        name: '我的当日盈亏',
        type: 'bar',
        data: data.map((point) => point.meDailyProfitLoss),
        barMaxWidth: 14,
        itemStyle: { color: CHART_COLORS.blue, opacity: 0.34 },
      },
      {
        name: '智能代理当日盈亏',
        type: 'bar',
        data: data.map((point) => point.agentDailyProfitLoss),
        barMaxWidth: 14,
        itemStyle: { color: CHART_COLORS.amber, opacity: 0.34 },
      },
      {
        name: '我的累计盈亏',
        type: 'line',
        data: data.map((point) => point.meCumulativeProfitLoss),
        symbol: 'circle',
        symbolSize: 5,
        lineStyle: { color: CHART_COLORS.blue, width: 2.5, type: 'solid' },
        itemStyle: { color: CHART_COLORS.blue },
        markLine: zeroLine,
      },
      {
        name: '智能代理累计盈亏',
        type: 'line',
        data: data.map((point) => point.agentCumulativeProfitLoss),
        symbol: 'emptyCircle',
        symbolSize: 6,
        lineStyle: { color: CHART_COLORS.amber, width: 2.5, type: 'solid' },
        itemStyle: { color: CHART_COLORS.amber },
      },
    ],
  } as EChartsOption) as Record<string, unknown>;
}

export default function ProfitLossTrendChart({
  data,
  updatedAt,
}: ProfitLossTrendChartProps) {
  const { theme } = useTheme();
  const option = useMemo(() => buildProfitLossTrendOption(data), [data, theme]);

  return (
    <ChartCard
      title="每日与累计盈亏趋势"
      subtitle="柱表示当日盈亏，线表示所选时段内的累计盈亏。只显示有结算的日期，单方无结算时当日按零计。"
      option={option}
      height={340}
      empty={data.length === 0}
      emptyReason="所选范围暂无结算"
      updatedAt={updatedAt}
    />
  );
}
