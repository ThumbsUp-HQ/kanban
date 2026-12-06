import React, { useState, type JSX } from 'react';
import { useParams } from 'react-router';
import { useQuery } from '@tanstack/react-query';
import { apiFetch } from '../../api/client';
import type { components } from '../../api/schema.gen';
import { CfdAreaChart } from './charts/CfdAreaChart';
import { CycleTimeScatterChart } from './charts/CycleTimeScatterChart';
import { AgingWipChart } from './charts/AgingWipChart';
import { MonteCarloForecastCard } from './charts/MonteCarloForecastCard';
import { CycleBurndownChart } from './charts/CycleBurndownChart';
import { AdvancedSection } from '../../ui/AdvancedSection';
import { FieldHelpHint } from '../../components/help/FieldHelpHint';
import { StudioDocLink } from '../../components/help/StudioDocLink';
import './FlowAnalyticsPage.css';

export type ProjectFlowMetricsResponse = components['schemas']['ProjectFlowMetricsResponse'];
export type ProjectCycleItem = components['schemas']['CycleResponse'];
export type BurndownResponse = components['schemas']['BurndownResponse'];

/**
 * Flow Telemetry Studio Page (KAN-79, KB-FLOW-METRICS-01).
 * Features Cumulative Flow Diagram (CFD), Aging WIP, Cycle and Lead Time Percentiles,
 * 10,000-trial Monte Carlo throughput forecasting, and Cycle Burndown charts.
 * Fully compliant with CSP Section 5.4 with zero inline styles.
 */
export function FlowAnalyticsPage(): JSX.Element {
  const { projectKey } = useParams<{ projectKey: string }>();
  const [windowDays, setWindowDays] = useState<number>(90);
  const [horizonDays, setHorizonDays] = useState<number>(14);
  const [targetItems, setTargetItems] = useState<number>(20);
  const [selectedCycleId, setSelectedCycleId] = useState<string>('');

  const key = projectKey ?? '';

  // Query flow metrics
  const {
    data: flowData,
    isLoading: isFlowLoading,
    error: flowError,
    refetch: refetchFlow,
  } = useQuery<ProjectFlowMetricsResponse>({
    queryKey: ['projects', key, 'analytics', 'flow', { windowDays, horizonDays, targetItems }],
    queryFn: async () => {
      const res = await apiFetch('GET', '/api/v1/projects/{project_ref}/analytics/flow' as never, {
        params: { project_ref: key },
        query: {
          window_days: windowDays,
          horizon_days: horizonDays,
          target_items: targetItems,
        },
      });
      return res as ProjectFlowMetricsResponse;
    },
    enabled: Boolean(key),
  });

  // Query cycles for cycle burndown integration
  const { data: cycles = [] } = useQuery<ProjectCycleItem[]>({
    queryKey: ['projects', key, 'cycles'],
    queryFn: async () => {
      const res = await apiFetch('GET', '/api/v1/projects/{project_ref}/cycles' as never, {
        params: { project_ref: key },
      });
      const data = res as { items?: ProjectCycleItem[] } | ProjectCycleItem[];
      return Array.isArray(data) ? data : data.items ?? [];
    },
    enabled: Boolean(key),
  });

  // Choose active or first cycle by default
  const effectiveCycleId =
    (selectedCycleId.length > 0 ? selectedCycleId : undefined) ??
    cycles.find((c) => c.status === 'active')?.id ??
    cycles[0]?.id ??
    '';
  const selectedCycle = cycles.find((c) => c.id === effectiveCycleId);

  // Query burndown for selected cycle
  const {
    data: burndownData,
    isLoading: isBurndownLoading,
  } = useQuery<BurndownResponse>({
    queryKey: ['cycles', effectiveCycleId, 'burndown'],
    queryFn: async () => {
      const res = await apiFetch('GET', '/api/v1/cycles/{cycle_id}/burndown' as never, {
        params: { cycle_id: effectiveCycleId },
      });
      return res as BurndownResponse;
    },
    enabled: Boolean(effectiveCycleId),
  });

  return (
    <div className="kb-flow-analytics" data-testid="flow-analytics-page">
      <header className="kb-flow-header">
        <div className="kb-flow-header-left">
          <div className="kb-flow-title-group">
            <h1>
              <span role="img" aria-hidden="true">📊</span>
              Flow Telemetry Studio
            </h1>
            <p>
              Statistical flow intelligence: Cumulative Flow, Cycle Time Percentiles, Aging WIP, and Monte Carlo Forecasting
            </p>
          </div>
          <div className="kb-flow-header-actions">
            <StudioDocLink
              href="/docs/statistical-flow-telemetry-and-lean-analytics#flow-telemetry-studio-ui-walkthrough"
              label="Flow Telemetry Guide ->"
              testId="flow-analytics-doc-link"
            />
          </div>
        </div>

        <div className="kb-flow-controls">
          <div className="kb-flow-control-group">
            <div className="kb-flow-label-row">
              <label htmlFor="flow-window-select" className="kb-flow-label">
                Historical Window:
              </label>
            </div>
            <select
              id="flow-window-select"
              className="kb-flow-select"
              data-testid="flow-window-select"
              value={windowDays}
              onChange={(e) => { setWindowDays(Number(e.target.value)); }}
            >
              <option value={30}>Last 30 Days</option>
              <option value={60}>Last 60 Days</option>
              <option value={90}>Last 90 Days</option>
              <option value={180}>Last 180 Days</option>
              <option value={365}>Last 365 Days</option>
            </select>
          </div>

          <div className="kb-flow-control-group">
            <div className="kb-flow-label-row">
              <label htmlFor="flow-horizon-input" className="kb-flow-label">
                Horizon <span className="kb-flow-default-badge">(Default: 14d)</span>:
              </label>
              <FieldHelpHint
                title="Forecast Horizon"
                fieldKey="horizon_days"
                summary="Future time window in days for Monte Carlo throughput forecasting ('How Many' items will be delivered)."
                defaultValue="14 days"
                docHref="/docs/statistical-flow-telemetry-and-lean-analytics#monte-carlo-probabilistic-delivery-forecasting"
                testId="flow-horizon-help"
              />
            </div>
            <div className="kb-flow-input-wrap">
              <input
                id="flow-horizon-input"
                type="number"
                className="kb-flow-input"
                data-testid="flow-horizon-input"
                min={1}
                max={366}
                value={horizonDays}
                onChange={(e) => { setHorizonDays(Math.max(1, Math.min(366, Number(e.target.value) || 14))); }}
              />
              <span className="kb-flow-unit">days</span>
            </div>
          </div>

          <div className="kb-flow-control-group">
            <div className="kb-flow-label-row">
              <label htmlFor="flow-target-items-input" className="kb-flow-label">
                Target Batch <span className="kb-flow-default-badge">(Default: 20)</span>:
              </label>
              <FieldHelpHint
                title="Target Batch Size"
                fieldKey="target_items"
                summary="Target number of items for Monte Carlo delivery date forecasting ('When' a fixed batch will be completed)."
                defaultValue="20 items"
                docHref="/docs/statistical-flow-telemetry-and-lean-analytics#monte-carlo-probabilistic-delivery-forecasting"
                testId="flow-target-items-help"
              />
            </div>
            <div className="kb-flow-input-wrap">
              <input
                id="flow-target-items-input"
                type="number"
                className="kb-flow-input"
                data-testid="flow-target-items-input"
                min={1}
                max={10000}
                value={targetItems}
                onChange={(e) => { setTargetItems(Math.max(1, Math.min(10000, Number(e.target.value) || 20))); }}
              />
              <span className="kb-flow-unit">items</span>
            </div>
          </div>
        </div>
      </header>

      {isFlowLoading && (
        <div className="kb-flow-empty" data-testid="flow-loading">
          Loading flow telemetry for project {key}...
        </div>
      )}

      {Boolean(flowError) && !isFlowLoading && (
        <div className="kb-flow-error" data-testid="flow-error" role="alert">
          <p>Failed to load flow telemetry for project {key}.</p>
          <button
            type="button"
            className="kb-btn-table-toggle"
            onClick={() => { void refetchFlow(); }}
          >
            Retry
          </button>
        </div>
      )}

      {!isFlowLoading && flowData && (
        <div className="kb-flow-grid">
          {/* Headline Flow KPIs (KAN-370) */}
          <div className="kb-flow-headline-kpis" data-testid="flow-headline-kpis">
            <div className="kb-flow-kpi-card" data-testid="kpi-throughput">
              <div className="kb-flow-kpi-label">Throughput</div>
              <div className="kb-flow-kpi-value">
                {flowData.monte_carlo.average_daily_throughput.toFixed(1)}{' '}
                <span className="kb-flow-kpi-unit">issues/day</span>
              </div>
              <div className="kb-flow-kpi-subtext">
                {flowData.cycle_lead_time.total_completed_in_window} completed in window
              </div>
            </div>

            <div className="kb-flow-kpi-card" data-testid="kpi-cycle-time">
              <div className="kb-flow-kpi-label">Cycle Time (P50 / P85)</div>
              <div className="kb-flow-kpi-value">
                {flowData.cycle_lead_time.cycle_time_percentiles.p50}d{' '}
                <span className="kb-flow-kpi-divider">/</span>{' '}
                {flowData.cycle_lead_time.cycle_time_percentiles.p85}d
              </div>
              <div className="kb-flow-kpi-subtext">
                Lead Time: {flowData.cycle_lead_time.lead_time_percentiles.p50}d (P50) / {flowData.cycle_lead_time.lead_time_percentiles.p85}d (P85)
              </div>
            </div>

            <div className="kb-flow-kpi-card" data-testid="kpi-wip-count">
              <div className="kb-flow-kpi-label">Active WIP Count</div>
              <div className="kb-flow-kpi-value">
                {flowData.aging_wip.total_active_wip}{' '}
                <span className="kb-flow-kpi-unit">in progress</span>
              </div>
              <div className="kb-flow-kpi-subtext">
                Across active flow columns
              </div>
            </div>
          </div>

          {/* Cumulative Flow Diagram (CFD) */}
          <CfdAreaChart
            points={flowData.cfd.points}
            states={flowData.cfd.states}
          />

          {/* Cycle Burndown Section */}
          <div className="kb-chart-card" data-testid="flow-cycle-burndown-section">
            <div className="kb-chart-header">
              <div>
                <h2>🔥 Sprint Cycle Burndown</h2>
                <p className="kb-chart-subtitle">
                  Inspect linear burndown trajectory against actual daily remaining scope
                </p>
              </div>
              {cycles.length > 0 && (
                <div className="kb-chart-actions">
                  <label className="kb-flow-control-group">
                    <span>Select Cycle:</span>
                    <select
                      className="kb-flow-select"
                      data-testid="flow-cycle-select"
                      value={effectiveCycleId}
                      onChange={(e) => { setSelectedCycleId(e.target.value); }}
                    >
                      {cycles.map((cyc) => (
                        <option key={cyc.id} value={cyc.id}>
                          {cyc.name} ({cyc.status})
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
              )}
            </div>

            {isBurndownLoading && (
              <p className="kb-flow-empty">Loading cycle burndown...</p>
            )}

            {!isBurndownLoading && (
              <CycleBurndownChart
                burndown={burndownData}
                cycleName={selectedCycle?.name}
              />
            )}
          </div>

          {/* Advanced Statistical Parameters (Progressive Disclosure - KAN-370) */}
          <AdvancedSection
            title="Advanced Statistical Parameters & Simulation"
            summary="Monte Carlo trial count (10,000), percentile band tunables (P50/P85/P95), aging WIP thresholds, and raw statistical tables"
            testId="flow-advanced-stats-section"
            defaultOpen={false}
          >
            <div className="kb-flow-advanced-grid">
              {/* Cycle & Lead Time Scatterplot */}
              <CycleTimeScatterChart
                points={flowData.cycle_lead_time.points}
                cycleTimePercentiles={flowData.cycle_lead_time.cycle_time_percentiles}
                leadTimePercentiles={flowData.cycle_lead_time.lead_time_percentiles}
                totalCompleted={flowData.cycle_lead_time.total_completed_in_window}
              />

              {/* Aging Work in Progress (WIP) */}
              <AgingWipChart
                activeIssues={flowData.aging_wip.active_issues}
                columnThresholds={flowData.aging_wip.column_thresholds}
                totalActiveWip={flowData.aging_wip.total_active_wip}
              />

              {/* Monte Carlo Throughput & Delivery Forecast */}
              <MonteCarloForecastCard
                forecast={flowData.monte_carlo}
              />
            </div>
          </AdvancedSection>
        </div>
      )}
    </div>
  );
}
export default FlowAnalyticsPage;
