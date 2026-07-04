# kellyfolio — Design

## 1. Goal and scope

Turn a user's subjective per-underlying judgements into Kelly-optimal position sizes.

- **Input**: "price × probability" scenarios per underlying, plus the current account state (positions, cash, NAV).
- **Output**: target weights, trade suggestions, expected portfolio growth and drawdown metrics.
- **Core value**: translating "if …, then …" views into the distribution and covariance structure the Kelly criterion needs.

In scope: multi-market stocks (incl. ETFs/ADRs), listed options (calls/puts), three view types, numerical Kelly with leverage and per-position caps.

Out of scope (by design): order splitting, liquidity/slippage modeling, taxes, multi-period/path-dependent rebalancing, FX risk over the rebalance window, alternative frameworks (risk parity, full Black-Litterman).

## 2. Core idea

The Kelly criterion maximizes long-run log wealth: given a return distribution, find weights `w*` maximizing `E[ln(1 + w·r)]`.

Full Kelly is extremely volatile and hypersensitive to estimation error, so practice uses **0.25–0.5× Kelly** (half Kelly keeps ~75% of the growth rate at half the variance). kellyfolio makes the fraction explicit (`kelly_fraction`) while keeping the risk caps hard (§5).

## 3. Inputs

### 3.1 Global config (`views.yaml` top level)

```yaml
risk_free: 0.045               # annualized risk-free rate
kelly_fraction: 0.4            # fraction of full Kelly actually bet (0.25–0.5 typical)
rebalance_horizon_days: 60     # optimization window; expected review cadence
max_leverage: 1.5              # hard cap on final gross Σ|w| (reachable)
max_position_weight: 0.25      # hard cap on each final |w| (reachable)
short_allowed: false
missing_view: error            # error | hold | passive | skip
trading_days_per_year: 252     # annualization basis for historical σ
history_days: 180              # lookback for the correlation matrix (calendar days)
synthetic_stock_for_views: false  # add a flat stock candidate for viewed-but-unheld names
view_distribution: johnson     # normal | cornish_fisher | johnson (§4.1); default johnson
view_shape_scaling: none       # none | cumulant — how view skew/kurt scale to T_rebal (§4.1)
max_underlying_exposure: null  # per-underlying Δ-adjusted exposure cap, NAV fraction (§5)
# higher_moment_matching: true|false   # deprecated; explicit values map to
#   cornish_fisher/normal for back-compat. view_distribution wins when set.
```

### 3.2 Views (`underlyings[]`)

Views attach to the **underlying**; all positions on it (stock + any number of option legs) share one scenario set.

| `view_type` | Use case | Time handling |
|---|---|---|
| `continuous` | long-term trend | scaled to `T_rebal` (μ linear, σ by √t) |
| `event` | a single dated event (earnings, ruling) | scenarios realize on the event date; passive walk otherwise |
| `composite` | trend + one or more event shocks | continuous baseline + multiplicative in-window jumps |

```yaml
underlyings:
  - ticker: ACME
    view_type: continuous
    view_horizon: 2027-06-04
    scenarios:
      - { name: bull, p: 0.25, price: 480 }
      - { name: base, p: 0.50, price: 400 }
      - { name: bear, p: 0.20, price: 300 }
      - { name: tail, p: 0.05, price: 220 }

  - ticker: BOLT
    view_type: event
    view_horizon: 2026-08-20          # earnings date
    scenarios:
      - { name: beat,   p: 0.45, price: 200 }
      - { name: inline, p: 0.40, price: 160 }
      - { name: miss,   p: 0.15, price: 125 }

  - ticker: CRUX
    view_type: composite
    continuous:
      view_horizon: 2027-06-04
      scenarios:
        - { name: bull, p: 0.30, price: 600 }
        - { name: base, p: 0.50, price: 450 }
        - { name: bear, p: 0.20, price: 280 }
    events:
      - name: earnings_q3
        date: 2026-10-22
        scenarios:                    # multiplicative: S → S × (1 + shock_pct/100)
          - { p: 0.40, shock_pct: +12 }
          - { p: 0.45, shock_pct:   0 }
          - { p: 0.15, shock_pct: -18 }
```

Probabilities are renormalized automatically; sums off by more than 5% are rejected. `current_price` / `exchange` / `currency` are filled by the template generator and price-refresh endpoints.

### 3.3 Account state

Users maintain only `views.yaml`. Position quantities, marks, cash and NAV load from the latest snapshot pulled via IBKR's Flex Web Service (`kellyfolio pull-account`). Multi-currency accounts are normalized to the base currency via the broker's fx rates; short positions store unsigned values with `side` as the single source of truth for direction.

Positions on underlyings with no view follow `missing_view`:

| policy | behavior |
|---|---|
| `error` (default) | abort, listing the missing tickers |
| `hold` | μ=0, σ from history, weight pinned at current |
| `passive` | μ=0, σ from history, optimizer may resize |
| `skip` | excluded entirely (still shown in the report) |

### 3.4 Correlation overrides

```yaml
correlation_overrides:
  - pair: [ACME, BOLT]
    rho: 0.70
```

Unlisted pairs use the historical estimate (§4.3). Override sets that break positive-semi-definiteness are projected back to the nearest PSD correlation matrix.

## 4. Pipeline

### 4.1 Views → terminal distribution at `T_rebal`

**`continuous`**

1. Scenario log-returns vs spot give the view-horizon moments: `μ = Σ pᵢ·ln(Pᵢ/P₀)`, `σ² = Σ pᵢ·(ln(Pᵢ/P₀) − μ)²`, plus skew `S` and excess kurtosis `K` from the same pmf.
2. Scale to the rebalance window (calendar days): `μ_T = μ·T/T_view`, `σ_T = σ·√(T/T_view)`.
3. Sample `S_T = S₀·exp(μ_T + σ_T·W(z))`, `z ~ N(0,1)`, where the monotone warp `W` is chosen by `view_distribution`.

**Marginal shape (`view_distribution`)** — all three keep mean 0 / variance 1, so μ_T/σ_T are untouched and the correlation copula is preserved (the warp is applied per-marginal after the correlated Gaussian draw):

| method | moments matched | notes |
|---|---|---|
| `normal` | μ, σ | `W(z)=z`; two-moment lognormal, thin symmetric tails |
| `cornish_fisher` | μ, σ, approx. S/K | polynomial quantile warp; shrunk toward 0 outside its monotonicity region (partial shape) |
| `johnson` (default) | μ, σ, **exact** S/K | Johnson SU/SB; covers the whole feasible moment plane; falls back to CF with a warning on the rare unfittable target |

Fat tails / asymmetry are *implied by the scenario pmf itself*: mass concentrated in the middle with small-probability extremes ⇒ `K > 0`; an evenly spread symmetric 0.25/0.5/0.25 view is actually *thin*-tailed (`K < 0`) — with Johnson matching it exactly, the simulated marginal is thinner-tailed than a lognormal and options look cheaper. Express fat tails explicitly through small-probability extreme scenarios (the Views page plots the exact fitted density for verification).

**Johnson details** — branch chosen by the target's position vs the lognormal line in the (skew², kurtosis) plane (solve `(w+2)√(w−1) = |S|` for `w = e^{σ²}`; on-line excess kurtosis is `w⁴+2w³+3w²−6`): above ⇒ SU (`T(u)=sinh u`, unbounded), below ⇒ SB (logistic, bounded). SU moments use the Johnson (1949) closed forms (exact — no quadrature truncation); SB moments use 96-point Gauss-Hermite quadrature. (γ, δ) are solved by grid seeding + multi-start damped Newton, with γ=0 seeded explicitly so symmetric targets can't fall into spuriously skewed local minima. If neither branch reaches RMS moment error ≤ 1e-3 the fit is rejected with a warning and the simulator falls back to Cornish-Fisher — never a silently wrong shape.

**Why 4 moments + Johnson** — within the "match moments + keep the Gaussian copula + monotone transform of Z" architecture, NIG and skewed-t cannot reach the platykurtic region (common for few-point views), Gram-Charlier/Edgeworth densities can go negative, and the Pearson system isn't a `W(z)` transform (needs numerical quantile inversion). Johnson is the only family that covers the full feasible plane *and* has the `W(z)` form. The considered alternative — skipping moment compression and quantile-mapping directly to a smoothed scenario CDF (`W(z)=F⁻¹(Φ(z))`) — preserves every feature of the view but makes the smoothing bandwidth a free parameter over 3–5 points; four-moment compression is the more robust trade-off, treating scenarios as representative points rather than the full support.

**Shape scaling across horizons (`view_shape_scaling`)**

- `none` (default) — S/K pass through unscaled: the view shape is taken literally at `T_rebal`. Understates shape when the window is much shorter than the view horizon.
- `cumulant` — i.i.d.-increment scaling: cumulants are linear in time, so with `s = T_rebal/T_view`, `S_T = S/√s` and `K_T = K/s` (a 60d window on a 1y view ⇒ ~2.5× skew, ~6× kurtosis). Scaled targets may dip below the feasibility bound `K ≥ S² − 2` (a two-point view sits exactly on it); the Johnson fitter lifts them onto the bound and CF shrinks, so no extra clamping is needed.

**Passive volatility** — legs without a scenario shape (missing-view hold/passive, out-of-window events, no-history fallback) use historical annualized σ scaled by *calendar* days: `σ_T = σ_annual·√(T_rebal/365)` (historical σ is annualized on 252 trading days; the two bases are kept consistent to avoid overstating the horizon σ).

**`event`** — event date inside the window: the discrete scenario set *is* the terminal distribution (see known approximations). Outside: passive walk.

**`composite`** — continuous baseline plus independent multiplicative `ln(1+shock)` jumps for each in-window event date.

⚠️ **Drift double-count**: total composite drift = continuous μ + Σ E[ln(1+shock)]. If an event's shocks have nonzero expectation, the continuous scenarios must *exclude* that event's average effect.

### 4.2 Positions → P&L at `T_rebal`

| position | valuation at `T_rebal` |
|---|---|
| stock | `qty × S_T` |
| option, `T_exp > T_rebal` | `BS(S_T, K, T_exp − T_rebal, iv, r)` with `iv` reverse-solved from the current market mark and held constant |
| option, `T_exp ≤ T_rebal` | intrinsic value at the `T_rebal` sample (approximation, see §7) |

Returns are unsigned per-unit (`V_T/V_0 − 1`); direction comes from the weight's sign.

### 4.3 Joint distribution

- Correlation: historical daily log-returns + Ledoit-Wolf shrinkage toward the constant-correlation target (closed-form intensity per Ledoit & Wolf 2004, "Honey, I Shrunk the Sample Covariance Matrix"), degenerate series dropped to identity rows, PSD repair after overrides.
- Marginals: user scenarios (subjective) win for σ and shape; history is used *only* for the cross-asset structure.
- ⚠️ Strong warps make realized *Pearson* correlation drift from the input (e.g. ρ=0.8 in, ≈0.6 realized under heavy skew/kurtosis) — what is preserved is the copula (rank correlation). Joint tail dependence (t-copula) would need a parameter no single-name scenario set can supply, so the Gaussian copula stays.

## 5. Optimization

Full Kelly is solved in a box inflated by `1/f` and the optimizable weights are then haircut by `f = kelly_fraction`:

```
max  E[ ln(1 + w·r) ]
s.t. Σ|wᵢ| ≤ max_leverage / f
     |wᵢ| ≤ max_position_weight / f
     |Σ_{j∈U} eⱼ·w_final_j| ≤ max_underlying_exposure     (optional, per underlying)
     wᵢ ≥ 0   (if short_allowed = false)
       →  w_final = f · w*
```

Interior solutions land at the classic `f·w*`; saturated ones sit exactly on the hard caps — so `max_position_weight` and `max_leverage` are **reachable ceilings on the final weights**, not shrunk by `f`. The `1 − Σ|w|` cash residual earns `r_f` inside the objective; held positions are pinned and never rescaled.

**Per-underlying Δ-adjusted exposure cap** (`max_underlying_exposure`, optional) — `max_position_weight` bounds an option leg only by *premium* weight: a 25% weight in far-OTM calls is a vastly larger bet than 25% in stock, and stock + several option legs on one name can each max their own cap. This cap bounds `Σ` over all legs of stock weight + option weight × `Δ·S/price` per underlying, as two smooth linear inequalities with analytic Jacobians. A held book already beyond the cap relaxes it to the held exposure (held positions are never force-liquidated).

**Log floor** — `ln(x)` is linearly extended below `x = 1e-6` (`ln(ε) + (x−ε)/ε`) instead of hard-clamped: the extension agrees with the analytic gradient `1/max(x, ε)` everywhere, so SLSQP's line search still sees a strong, consistent push away from ruin paths (a flat clamp would zero the true derivative there while the supplied gradient stayed huge, stalling convergence exactly where it matters).

Numerical optimization (SLSQP) rather than the closed form `Σ⁻¹μ` because option payoffs are non-linear and the return distributions are skewed and fat-tailed — the Gaussian approximation misprices exactly the positions this tool exists to size.

**Diagnostics** in the report: Black-Litterman reverse-implied return per position (`r_f + (1/f)·Σ·w_current` — above the view's μ means currently overweight); correlation condition number (> 100 flags near-collinearity); view-implied annualized vol vs option market IV ("expensive vol" flag); bankruptcy-path clamp counts; blind-spot note when skipped positions carry material gross exposure.

## 6. Architecture

```
kellyfolio/
├── config.py            env-driven runtime config (KELLYFOLIO_*)
├── models.py            pydantic domain models + probability normalization
├── engine.py            orchestration: load → simulate → price → optimize
├── report.py            plain-text report
├── core/                pure math, no I/O
│   ├── shape.py         Johnson SU/SB + Cornish-Fisher transforms
│   ├── simulate.py      correlated Monte Carlo terminal prices
│   ├── correlate.py     Ledoit-Wolf correlation + PSD repair
│   ├── options.py       Black-Scholes price / greeks / implied vol
│   ├── payoff.py        per-position return matrix
│   └── optimize.py      fractional-Kelly SLSQP solve
├── data/                all I/O
│   ├── accounts.py      snapshot storage + parsing
│   ├── views.py         views.yaml load/save/backups/template
│   ├── flex.py          IBKR Flex Web Service client
│   └── providers/       market data: base protocol, IBKR (TWS), yfinance
├── cli/                 pull-account · portfolio init|run|explain · serve
└── server/              FastAPI app + routes + background run manager
web/                     React + Vite + Tailwind + shadcn/ui frontend
```

Boundaries: `core` never touches the filesystem or network; `data` owns all I/O; `cli` and `server` are thin shells over `engine` and `data`. The chart in the Views page reconstructs the *exact* warp the simulator samples from via the `shape_fit` endpoint — the fitting solver exists in one place only (`core/shape.py`).

## 7. Known approximations

- Realized Pearson correlation drifts from the input under strong marginal warps (the copula is what's preserved).
- An in-window `event` view replaces that ticker's continuous column with discrete sampling: decorrelated from the rest of the book, and no diffusion between the event date and `T_rebal`.
- Options expiring inside the window are valued as intrinsic at the `T_rebal` price sample (not the price at expiry).
- IV inversion uses European no-arbitrage bounds; deep-ITM American puts can legitimately mark above the European ceiling (early-exercise premium) and are then held at current weight, with a note.
- Skipped positions don't consume `max_leverage` budget and are absent from portfolio risk stats (a note fires when their gross exposure exceeds 1%).
- `view_shape_scaling: none` (default) takes view S/K literally at `T_rebal`, understating shape at short windows (`cumulant` is the opt-in correction).
- Vol-of-vol is zero (options re-price at today's IV); FX over the window is ignored.

## 8. Appendix: Kelly criterion

Discrete bet: `f* = (b·p − q)/b` with win probability `p`, `q = 1−p`, net odds `b`.

Continuous, multi-asset (Gaussian approximation): `f* = Σ⁻¹·μ` for excess returns `μ` and covariance `Σ` — the closed form kellyfolio replaces with path-level numerical optimization.

Practical notes: full Kelly routinely draws down 50%+; input error (above all in μ) dominates all other risks. Use a fraction, and treat the output as decision support, not gospel.
