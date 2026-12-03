// Copyright 2026 Kanban Platform Contributors
// Apache-2.0 License. See LICENSE for details.

import { createContext, useContext } from 'react';
import {
  DEFAULT_PROJECT_EFFECTIVE_FEATURES,
  type ProjectEffectiveFeatures,
  type ProjectFeatureOverrides,
} from '../features/feature-toggles/featureToggles';

export interface ProjectRouteContextValue {
  readonly projectKey: string;
  readonly projectName: string;
  readonly modulesEnabled: boolean;
  readonly effectiveFeatures?: ProjectEffectiveFeatures | undefined;
  readonly featureOverrides?: ProjectFeatureOverrides | undefined;
  readonly projectLoaded?: boolean | undefined;
  readonly capabilities: string[];
  readonly isProjectAdmin: boolean;
}

export const ProjectRouteContext = createContext<ProjectRouteContextValue>({
  projectKey: '',
  projectName: '',
  modulesEnabled: true,
  effectiveFeatures: DEFAULT_PROJECT_EFFECTIVE_FEATURES,
  featureOverrides: {},
  capabilities: [],
  isProjectAdmin: false,
});

export function useProjectRouteContext(): ProjectRouteContextValue {
  return useContext(ProjectRouteContext);
}
