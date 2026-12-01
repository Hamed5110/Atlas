# ATLAS HCM 3.0.17 — dashboard live + responsive UX

## Fixes
- **Dashboard updates:** `invalidateDashboardData` busts KPIs, insights, amount balance, nav badges, forecast, recent tickets after allocation/loan/pending actions; dashboard queries `staleTime: 0` + refetch on mount/focus.
- **Open tickets KPI** counts `draft` + `submitted` + `approved` (matches pending desk “not yet posted”).
- **Responsive / alignment:** PageHeader stacks on mobile with `min-w-0`; EmptyState/ErrorState wrap long errors; StatCard + money values shrink; A4 print preview `min(100%, 210mm)`; dialogs `min-w-0 max-w-full`; loans filters full-width on small screens; `.stat-grid` / `.page-stack` never force horizontal scroll.

## Upgrade
Same AppId. Install over previous; DataDir kept.
