/**
 * Board Layout Switcher (KB-P3-34, S6.3, KAN-52).
 * Accessible radiogroup with 5 views (Issues, Board, Table, Calendar, Timeline) and responsive collapse.
 */

import React, {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  useTransition,
  type JSX,
  type KeyboardEvent,
} from 'react';
import {
  useInRouterContext,
  useLocation,
  useNavigate,
  useSearchParams,
} from 'react-router';
import { useProjectRouteContext } from './ProjectRouteContext';
import {
  DEFAULT_PROJECT_EFFECTIVE_FEATURES,
  type ProjectEffectiveFeatures,
} from '../features/feature-toggles/featureToggles';
import './LayoutSwitcher.css';

export type LayoutOption = 'list' | 'board' | 'table' | 'calendar' | 'timeline';

export interface LayoutConfig {
  readonly id: LayoutOption;
  readonly label: string;
}

export const LAYOUT_OPTIONS: readonly [LayoutConfig, ...LayoutConfig[]] = [
  { id: 'list', label: 'Issues' },
  { id: 'board', label: 'Board' },
  { id: 'table', label: 'Table' },
  { id: 'calendar', label: 'Calendar' },
  { id: 'timeline', label: 'Timeline' },
] as const;

const VALID_LAYOUTS: ReadonlySet<string> = new Set(
  LAYOUT_OPTIONS.map((o) => o.id),
);

const PATH_LAYOUT_PATTERN = /^(.*)\/(board|table|calendar|timeline)\/?$/;

export function normalizeLayout(value: string | null | undefined): LayoutOption {
  if (value && VALID_LAYOUTS.has(value.toLowerCase())) {
    return value.toLowerCase() as LayoutOption;
  }
  return 'list';
}

export interface LayoutSwitcherProps {
  value?: LayoutOption;
  onChange?: (layout: LayoutOption) => void;
  className?: string;
  effectiveFeatures?: Partial<ProjectEffectiveFeatures> | null | undefined;
}

interface LayoutSwitcherInnerProps extends LayoutSwitcherProps {
  readonly searchParams: URLSearchParams | null;
  readonly setSearchParams: ((params: URLSearchParams) => void) | null;
  readonly pathname: string;
  readonly navigateFn: ((to: string) => void) | null;
}

function LayoutSwitcherRouted(props: LayoutSwitcherProps): JSX.Element | null {
  const [searchParams, setSearchParams] = useSearchParams();
  const loc = useLocation();
  const nav = useNavigate();
  const navigateFn = useCallback(
    (to: string) => {
      void nav(to);
    },
    [nav],
  );
  return (
    <LayoutSwitcherInner
      {...props}
      searchParams={searchParams}
      setSearchParams={setSearchParams}
      pathname={loc.pathname}
      navigateFn={navigateFn}
    />
  );
}

export function LayoutSwitcher(props: LayoutSwitcherProps): JSX.Element | null {
  const inRouter = useInRouterContext();
  if (inRouter) {
    return <LayoutSwitcherRouted {...props} />;
  }
  return (
    <LayoutSwitcherInner
      {...props}
      searchParams={null}
      setSearchParams={null}
      pathname=""
      navigateFn={null}
    />
  );
}

function LayoutSwitcherInner({
  value: valueProp,
  onChange: onChangeProp,
  className,
  effectiveFeatures: effectiveFeaturesProp,
  searchParams,
  setSearchParams,
  pathname,
  navigateFn,
}: LayoutSwitcherInnerProps): JSX.Element | null {
  const projectCtx = useProjectRouteContext();

  const resolvedFeatures =
    effectiveFeaturesProp ?? projectCtx.effectiveFeatures ?? DEFAULT_PROJECT_EFFECTIVE_FEATURES;

  const visibleOptions = useMemo<readonly LayoutConfig[]>(
    () =>
      LAYOUT_OPTIONS.filter(
        (opt) => opt.id === 'list' || resolvedFeatures[opt.id] !== false,
      ),
    [resolvedFeatures],
  );

  const pathMatch = PATH_LAYOUT_PATTERN.exec(pathname);
  const pathLayout = pathMatch?.[2] as LayoutOption | undefined;
  const rawParam = searchParams?.get('layout');
  const candidateLayout: LayoutOption =
    valueProp ?? (rawParam ? normalizeLayout(rawParam) : (pathLayout ?? 'list'));
  const activeLayout: LayoutOption = visibleOptions.some((o) => o.id === candidateLayout)
    ? candidateLayout
    : 'list';

  const [menuOpen, setMenuOpen] = useState(false);
  const [, startTransition] = useTransition();
  const containerRef = useRef<HTMLDivElement>(null);
  const buttonRefs = useRef<(HTMLButtonElement | null)[]>([]);

  useEffect(() => {
    if (!menuOpen) return;
    const handleOutsideClick = (e: MouseEvent): void => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setMenuOpen(false);
      }
    };
    const handleEscape = (e: globalThis.KeyboardEvent): void => {
      if (e.key === 'Escape') {
        setMenuOpen(false);
      }
    };
    document.addEventListener('mousedown', handleOutsideClick);
    document.addEventListener('keydown', handleEscape);
    return () => {
      document.removeEventListener('mousedown', handleOutsideClick);
      document.removeEventListener('keydown', handleEscape);
    };
  }, [menuOpen]);

  const handleSelect = useCallback(
    (opt: LayoutOption) => {
      setMenuOpen(false);
      startTransition(() => {
        onChangeProp?.(opt);
        if (pathMatch?.[1] && navigateFn && searchParams) {
          const next = new URLSearchParams(searchParams);
          next.set('layout', opt);
          navigateFn(`${pathMatch[1]}/issues?${next.toString()}`);
        } else if (searchParams && setSearchParams) {
          const next = new URLSearchParams(searchParams);
          next.set('layout', opt);
          setSearchParams(next);
        }
      });
    },
    [onChangeProp, pathMatch, navigateFn, searchParams, setSearchParams],
  );

  // KAN-602: When only Issues remains enabled, hide the switcher cleanly instead of showing a 1-item menu.
  if (visibleOptions.length <= 1) {
    return null;
  }

  const handleKeyDown = (e: KeyboardEvent<HTMLButtonElement>, index: number): void => {
    let nextIndex = index;
    if (e.key === 'ArrowRight' || e.key === 'ArrowDown') {
      e.preventDefault();
      nextIndex = (index + 1) % visibleOptions.length;
    } else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') {
      e.preventDefault();
      nextIndex = (index - 1 + visibleOptions.length) % visibleOptions.length;
    }

    if (nextIndex !== index) {
      const nextOpt = visibleOptions[nextIndex];
      if (nextOpt) {
        handleSelect(nextOpt.id);
        buttonRefs.current[nextIndex]?.focus();
      }
    }
  };

  const activeConfig =
    visibleOptions.find((o) => o.id === activeLayout) ?? visibleOptions[0] ?? LAYOUT_OPTIONS[0];

  return (
    <div
      ref={containerRef}
      className={`kb-layout-switcher ${className ?? ''}`}
    >
      {/* Desktop Segmented Control */}
      <div
        className="kb-layout-switcher-desktop"
        role="radiogroup"
        aria-label="Layout"
      >
        {visibleOptions.map((opt, i) => {
          const isSelected = opt.id === activeLayout;
          return (
            <button
              key={opt.id}
              ref={(el) => {
                buttonRefs.current[i] = el;
              }}
              type="button"
              role="radio"
              aria-checked={isSelected}
              tabIndex={isSelected ? 0 : -1}
              onClick={() => { handleSelect(opt.id); }}
              onKeyDown={(e) => { handleKeyDown(e, i); }}
              className={`kb-layout-switcher-btn ${isSelected ? 'kb-layout-switcher-btn--selected' : ''}`}
            >
              {opt.label}
            </button>
          );
        })}
      </div>

      {/* Responsive Collapsed Dropdown (<= 1279px) */}
      <div className="kb-layout-switcher-mobile">
        <button
          type="button"
          aria-haspopup="menu"
          aria-expanded={menuOpen}
          aria-label={`Layout: ${activeConfig.label}`}
          onClick={() => { setMenuOpen(!menuOpen); }}
          className="kb-layout-switcher-mobile-btn"
        >
          <span className="kb-layout-switcher-mobile-label">
            <span className="kb-layout-switcher-prefix">Layout: </span>
            {activeConfig.label}
          </span>
          <span aria-hidden="true">▾</span>
        </button>

        {menuOpen && (
          <div
            role="menu"
            aria-label="Layout menu"
            className="kb-layout-switcher-menu"
          >
            {visibleOptions.map((opt) => {
              const isSelected = opt.id === activeLayout;
              return (
                <button
                  key={opt.id}
                  type="button"
                  role="menuitemradio"
                  aria-checked={isSelected}
                  onClick={() => { handleSelect(opt.id); }}
                  className={`kb-layout-switcher-menu-item ${isSelected ? 'kb-layout-switcher-menu-item--selected' : ''}`}
                >
                  {opt.label}
                </button>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
