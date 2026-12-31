# Primary Source Excerpts: KAN-943

## 1. `kanban/web/src/app/routes.tsx` (lines 636-643, 724-740)
```tsx
  const hasProjectAdmin = displayProjects.some(
    (p) =>
      p.is_project_admin === true ||
      p.capabilities?.includes('ADMIN') === true ||
      p.capabilities?.includes('PROJECT_ADMIN') === true,
  );
  const canConfigureAutomation = !isViewer && (canCreateProject || hasProjectAdmin);
  const primaryKey = displayProjects[0]?.identifier ?? '';
```
```tsx
            <span className="kb-workspace-onboarding-strip__hint">
              Tell your agent &quot;point me at /llms.txt at any time to reconfigure&quot;.
            </span>
          </div>
          <div className="kb-workspace-onboarding-strip__actions">
            {canConfigureAutomation && (
              <Link
                to={configureOnboardingTo}
                className="kb-workspace-onboarding-strip__link"
                data-testid="workspace-home-configure-onboarding-link"
              >
                Configure Automation Level -&gt;
              </Link>
            )}
```

## 2. `kanban/web/src/components/onboarding/AgentQuickSetupCard.tsx` (lines 232-238)
```tsx
      <p
        className="kb-agent-quick-setup-reconfigure-hint"
        data-testid="agent-quick-setup-reconfigure-hint"
      >
        Automation Levels 1-4: tell your agent &quot;point me at /llms.txt at any time to
        reconfigure&quot; whenever you want to adjust skills, planning fan-out, or closing gates.
      </p>
```

## 3. `kanban/web/src/features/settings/AgentOnboardingPromptCard.tsx` (lines 883-889)
```tsx
      <div className="kb-agent-onboarding-reconfigure-wrap">
        <Callout variant="tip" compact testId="onboarding-reconfigure-notice">
          Need to adjust later? Tell your agent{' '}
          <code>&quot;point me at /llms.txt at any time to reconfigure&quot;</code> to switch
          levels, skills, planning sub-agents, or closing gates.
        </Callout>
      </div>
```
