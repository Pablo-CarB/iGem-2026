Overall the model is broken up into 3 distinct "modelling challenges"
1. Bacterial survival?
    - This is the question of figuring out how well the bacteria will survive in any given plot of soil
2. Napthalene "Stickiness"
    - This is figuring out the propensity for napthalene to stick to any particular plot of soil and how much of it is actually available to the bacteria
3. Projecting Forward
    - This is taking the previous two and moving forward in time

These three feed into each other multiplicatively. The final per-cell recommendation is basically:

**Worth-seeding score ≈ (Can the bacteria survive here?) × (Can they reach the napthalene?) × (Will the napthalene stick around long enough to matter?)**

Each one ranges 0 to 1 and they multiply because any one being near-zero removes all reason to seed there. Perfect soil with no pollution is useless, lots of pollution the bacteria can't physically touch is useless, and pollution that evaporates in a day is useless.

# 1. Bacterial Survival Prediction

The first thing to consider is how the different "effects" on our bacterial growth rate will combine. A bacteria in bad pH might have a certain growth rate compared to optimal, and bacteria in bad temperature will also have a different growth rate compared to optimal.

**Zwietering Gamma hypothesis**
$$\mu = \mu_{\text{optimal}}\cdot \gamma(pH)\cdot \gamma(T)\cdot \gamma(\alpha_w) \cdots $$
- each gamma ($\gamma$) is a number between 0 and 1 that represents how that effect changes the growth rate
- this model assumes independence of events, this is obviously not true but an easy assumption that saves a lot on experiments

**Temperature's Gamma**

The Ratkowsky-Rosso model

$$\sqrt{\mu(T)} = b\cdot(T-T_{\text{min}})\left [ 1-e^{c\cdot(T-T_{max})}\right ]$$

$$\gamma(T) = \frac{\mu(T)}{\mu(T_{opt})}$$

- $b$ the slope, just an experimentally observed parameter. Note that b cancels out for the gamma!
- $c$ same thing as b but just another parameter controlling  how sharply the growth rate falls off as temperature approaches $T_{max}$
- $T_{min}$ the theoretical minimum temperature at which growth rate is zero. It is a conceptual extrapolation, generally a few degrees below the actual observed minimum growth temperature
- $T_{max}$ same thing as $T_{min}$ just for maximum instead
- $T$ the temperature
- need to normalize the model to get a $\gamma \in [0,1]$, an alternative is the Rosso CTMI (Cardinal Temperature Model with Inflection) instead of Ratkowsky-Rosso which doesn't need this
- **Careful with the normalization:** Ratkowsky models $\sqrt{\mu}$, so $\mu$ itself is the square of the bracketed expression. When you normalize $\gamma(T) = \mu(T)/\mu(T_{opt})$ you must *square* the ratio. $b$ cancels, leaving $\gamma$ depending only on the cardinal temperatures and $c$. $T_{opt}$ isn't free; it's wherever $d\mu/dT = 0$, found from the fitted $T_{min}$, $T_{max}$, $c$. (The CTMI alternative is built to run 0→1→0 with the optimum normalized to 1 by construction, so it needs no post-hoc normalization might be cleaner)

**pH's Gamma**

$$\gamma(pH) = \frac{(pH-pH_{\text{min}})(pH_{\text{max}}-pH)}{(pH-pH_{\text{min}})(pH_{\text{max}}-pH)-(pH-pH_{\text{opt}})^2}$$

- $pH_{min}$ the theoretical minimum pH at which growth rate falls to zero.
- $pH_{max}$ the theoretical maximum pH at which growth rate falls to zero.
- $pH_{opt}$ the theoretical optimum pH at which growth rate is it's maximum.
- this is the Rosso cardinal pH form

**Water Activity's Gamma**

$$\gamma(\alpha_w) = \frac{\alpha_w-\alpha_{w,\text{min}}}{1-\alpha_{w,\text{min}}}$$

- $\alpha_w$ the current activity of water
- $\alpha_{w,min}$ the theoretical minimum water activity at which growth rate falls to zero. It is an extrapolated conceptual value.
- This is the McMeekin/Ratkowsky water-activity term (https://enviromicro-journals.onlinelibrary.wiley.com/doi/10.1111/j.1365-2672.1987.tb02687.x). Importantly this is **empirical, not mechanistic** 
- The "1" in the denominator is just $a_{w,opt} \approx 1$ for non-halophiles like *P. putida*.

**A caveat that matters for soil:** $a_w$ relates to soil water potential $\psi$ by the Kelvin equation,
$$a_w = \exp\!\left(\frac{\psi M_w}{RT\rho_w}\right) \approx \exp\!\left(\frac{\psi[\text{MPa}]}{137}\right)$$
Because $\psi$ in the wet, life-supporting range is tiny next to that 137 MPa scaling constant, $a_w$ stays between ~0.99 and 1.0 across almost the entire range that supports life (field capacity $\psi=-0.033$ MPa → $a_w=0.9998$; wilting point $\psi=-1.5$ MPa → $a_w=0.989$). *P. putida*'s $a_{w,min}\approx0.95$ corresponds to $\psi\approx-7$ MPa, far drier than wilting point. **So $\gamma(a_w)$ is pinned near 1 in essentially every cell wet enough for the bacteria to be active.** Keep it for completeness, but the moisture factor that actually limits *P. putida* is better handled separately (below).

**A moisture/oxygen gamma (the term that actually discriminates)**

Moisture genuinely limits *P. putida*, but with an *optimum* (~40% moisture, Filonov), not "wetter is better," because of two competing effects:
- **too dry:** thin water films, substrate and bacteria can't move, desiccation stress
- **too wet:** pores fill with water, oxygen can't diffuse in, and napthalene degradation is strictly aerobic, so drowning the soil starves the enzyme of O₂

So the right shape is a **hump in moisture** (or matric potential), peaking near field capacity:
$$\gamma(\text{moisture}) = \frac{(\theta - \theta_{min})(\theta_{max} - \theta)}{(\theta_{opt}-\theta_{min})(\theta_{max}-\theta_{opt})}$$
with $\theta_{opt}$ near field capacity, $\theta_{max}$ approaching saturation (where O₂ chokes off), $\theta_{min}$ near wilting point. This catches the too-dry/too-wet tradeoff that $a_w$ cannot.

**Getting $\theta$, $\psi$, $a_w$ from SSURGO.** SSURGO has *no water-activity field*. It gives water *content at fixed potentials* , `wthirdbar_r` (field capacity, −1/3 bar) and `wfifteenbar_r` (wilting point, −15 bar). To get $\psi$ at the *current* moisture you fit a water-retention curve (van Genuchten) through those points, using pedotransfer functions (e.g. Rosetta) on SSURGO texture (sand/silt/clay %) and bulk density to get the parameters $\{\theta_r,\theta_s,\alpha,n\}$:
$$\theta(\psi) = \theta_r + \frac{\theta_s - \theta_r}{[1 + (\alpha|\psi|)^n]^{1-1/n}}$$
Invert it for the current $\theta$ → $\psi$ → Kelvin → $a_w$. The *current* $\theta$ itself comes from a water-balance bucket model driven by gridMET precipitation and ET (or a soil-moisture product like SMAP/NLDAS), since SSURGO only gives the static curve, not today's state.

**The oxygen hard stop.** Separately from the smooth moisture hump, waterlogged/anoxic cells get a hard cutoff (see Section 3) , napthalene dioxygenase cannot function without O₂, so $\gamma(O_2)\to 0$ there as a kill switch, not a soft penalty.

More gamma's can be added later if we want...

**Bacterial Growth**

$$\frac{dX}{dt} = \mu X \left(1-\frac{X}{X_{max}}\right)-k_dX \hspace{1cm}\mu=\mu_{max}\frac{S}{K_S+S}$$

- $\frac{dX}{dt}$ change in biomass with respect to time
- $X$ the biomass (bacteria), e.g. CFU/g or mg cells/L , **not** the pollutant
- $S$ the substrate (dissolved napthalene), the food; same as $C_w$ from Section 2
- $X_{max}$ carrying capacity (crowding/space limit)
- $k_d$ first-order death rate constant (predation by natives, starvation, stress). For *P. putida* in soil $k_d \approx 0.17$/day
- $\mu_{max}$ max specific growth rate; carries the gamma product from above: $\mu_{max}^{\text{local}} = \mu_{opt}\prod\gamma_i$
- $K_S$ half-saturation constant
- first term is logistic growth, second term is death rate (simple first order)
- monod equation (what defines $\mu$) makes the growth rate depend on the amount of food

**Reading this equation.** It's logistic-minus-death, but with two important wrinkles:
- **Establishment threshold.** Setting $dX/dt=0$ gives $X^* = X_{max}(1 - k_d/\mu)$. So the population settles *below* carrying capacity, and **if $k_d > \mu$ it can't establish at all**, it decays to extinction no matter how suitable the plot looked. The biologically important content for us is the inequality $\mu > k_d$. This also sets the **re-seeding schedule**: since the seeded population decays at $k_d$, the degradation you "buy" by seeding fades and must be renewed.
- **For per-cell scoring you don't integrate**, you just evaluate the instantaneous rate / check $\mu > k_d$. At low biomass right after seeding $X \ll X_{max}$, so the logistic brake $\approx 1$ and can be dropped. The logistic $X_{max}$ term is actually the most expendable piece; for forward projection (Section 3) it's better replaced by letting *substrate depletion* be the natural brake (see the coupled system there).

# 2. Napthalene "Stickiness" Prediction

To talk about how much napthalene "sticks" to soil we need to also talk about what it means for napthalene to be in the soil.

Napthalane is in 3 different states within the soil
- Sorbed $\rightarrow$ Napthalene that is stuck to organic matter in the soil, not accesible
- Dissolved $\rightarrow$ Napthalene is dissolved in water pockets in the soil, can be consumed by bacteria
- Vapor $\rightarrow$ Napthalene that is stuck in air pockets in the soil, is ready to be volatalize out of the soil

These 3 states are in equlibrium

$$C_T=\rho_bC_s+\theta_w C_w+\theta_a C_a$$
- $C_T$ is the total concentration of napthalene per soil chunk (mg/L) 
- $\rho_b$ bulk density of the soil, the mass of dry soil solids per unit total volume. In SSURGO this should be dbthirdbar_r
- $C_s$ sorbed concentration of napthalene, ie mass of napthalene stuck (per kg solids)
- $\theta_w$ volumetric water content, litres of pore water per unit total volume, dimensionless
- $C_w$ dissolved concentration, naphthalene in the pore water, per litre of water (mg/L)
- $\theta_a$ air-filled porosity, litres of pore air per unit total volume, dimensionless
- $C_a$ vapor concentration, naphthalene in the soil air, per litre of air (mg/L)

The reason for the structure is unit-matching: each phase concentration is measured *per amount of its own phase*, so you can't just add them. Each is multiplied by how much of that phase is present per unit total volume ($\rho_b$, $\theta_w$, $\theta_a$), which drags all three terms onto a common "mg per litre of bulk soil" basis so the sum is legitimate. For napthalene the $\rho_b C_s$ term dominates , most of the mass is sorbed , which is why $C_w$ (the only phase the bacteria see) ends up small even when $C_T$ is large.

These different concentrations are related by

$$C_s = K_d C_w \hspace{1cm} K_d=f_{oc}K_{oc}$$

- $f_{oc}$ amount of organic carbon in the soil, SSURGO om_r (note $f_{oc} = 0.58 \times$ om/100, the van Bemmelen factor)
- $K_{oc}$ organic carbon-water partition coefficient, This is napthalene dependent and can vary widely. Might have to change based on soil type ($\log K_{oc}$ central ~3.15, i.e. $K_{oc}\approx1300$ L/kg)

$$C_a = (H/RT)\cdot C_w$$
- $H$ is Henry's constant, $R$ the gas constant, $T$ temperature

**Retardation factor.** The same partitioning gives how much slower napthalene moves than water:
$$R = 1 + \frac{\rho_b K_d}{\theta_w} \approx 120$$
This $R \approx 120$ (≈ 8 mm/yr) is why leaching/deep transport is negligible for napthalene (used in Section 3).

**Bioavailability**

Putting together everything we can get the bioavailability number $B_n$. This number basically is the ratio of how fast napthalene becomes accessible (desorption supply) vs how fast the bacteria want to consume it (uptake demand).

This is super useful because just by looking at the number we can tell wether or not it is useful to add more bacteria.

- $Bn \gg 1 \rightarrow$ bacteria are the bottleneck, there is enough napthalene available in the soil it's the bacteria's degradation which is kinetically limited. **Adding more bacteria will help**.
- $Bn \ll 1 \rightarrow$ napthalene mass transfer is the bottleneck, it isn't becoming bioavailable fast enough (ie stuck to organic matter or evaporating). **Adding more bacteria will not help**.

$$B_n = \frac{supply}{demand}$$

$$B_n = \frac{k_{mt}C_{w}}{q_{max}X\frac{C_{w}}{K_s+C_{w}}} = \frac{k_{mt}(K_{s}+C_{w})}{q_{max}X}$$
- $k_{mt}$ mass transfer rate, ie how fast $C_w$ is replenished once the bacteria eat it
- $X$ the biomass of the bacteria
- $q_{max}$ the maximum specific uptake rate, the fastest a given amount of biomass can consume napthalene when food is unlimited (the plateau of the Monod curve). Units: mass substrate per mass biomass per time. Related to $\mu_{max}$ by the yield: $\mu_{max} = Y\cdot q_{max}$. For *P. putida* on napthalene, ~0.65 h⁻¹.
- $K_s$ the half-saturation constant, the substrate concentration at which uptake runs at half of $q_{max}$. Sets where the "knee" of the curve is; low $K_s$ means high affinity (ramps up even at trace concentrations). For *P. putida* ~395 mg/L.
- the shape of $\frac{[S]}{K_s+[S]}$ is basically there to take into account how the bacteria saturate: at low substrate the uptake transporters mostly sit idle and the rate rises linearly with food, but at high substrate every transporter is occupied and the rate flattens to a ceiling ($q_{max}$).

**Why $C_w$ alone isn't enough (why we need $k_{mt}$).** The $C_w$ from equilibrium partitioning is a snapshot of the dissolved pool. Once bacteria are eating, they draw $C_w$ down below equilibrium, and desorption has to refill it. The sustained rate is a balance between desorption refilling the pool, $k_{mt}(C_w^* - C_w)$, and bacteria draining it, $\sim k_1 C_w$. Two soils with identical equilibrium $C_w$ behave completely differently depending on $k_{mt}$: large $k_{mt}$ keeps the pool topped up (bacteria-limited), tiny $k_{mt}$ lets it crash to near-zero (desorption-limited). Picture $C_w$ as the water currently in a bucket and $k_{mt}$ as the width of the refill pipe, knowing how full the bucket is right now tells you nothing about whether it survives contact with a fast scooper. So $C_w$ tells you *how much* food there is now; $k_{mt}$ tells you *how fast it comes back*.

**The clean form.** Because napthalene's solubility (~31 mg/L) is far below $K_S$ (~395 mg/L), we always have $C_w \ll K_S$, the Monod term collapses to first-order, and:
$$B_n \approx \frac{k_{mt}K_S}{q_{max}X} = \frac{k_{mt}}{k_1}, \qquad k_1 = \frac{q_{max}X}{K_S}$$
i.e. **desorption rate ÷ biodegradation rate** , whichever is slower is the bottleneck. Adding bacteria raises $X$ → raises $k_1$ (demand) but does nothing to $k_{mt}$ (supply), which is exactly why it only helps when $B_n \gg 1$.

**Decision rule (with the fuzzy middle):**
- $B_n > 3$ → kinetically limited → **seed more, it helps**
- $B_n < 0.3$ → mass-transfer limited → **more bacteria useless; flag for surfactant**
- $0.3 \le B_n \le 3$ → mixed regime → modest returns; surfactant + bacteria together is the strong play

**Finding $k_{mt}$ is the hard part**, it's a property of the napthalene–soil–water system, not a fundamental constant, and it carries high uncertainty. Three options:
- **(A) Fit it from a desorption experiment** (gold standard). Spike soil, put it in water, track aqueous concentration over time, fit a two/three-compartment first-order model ($S(t)/S_0 = F_{rap}e^{-k_{rap}t} + F_{slow}e^{-k_{slow}t} + \dots$). The *slow-fraction* rate is what gates bioavailability over a weeks-long campaign. This is a great iGEM characterization result. (Aging shifts mass from fast → slow pools, which is exactly why aged contamination is less bioavailable.)
- **(B) Estimate from a film/diffusion correlation** (no experiment). Either a stagnant-film model $k_{mt} = k_f a /(1 + K_d\rho_b/\theta_w)$ with $k_f$ from a Sherwood correlation, or an intraparticle-diffusion model $k_{mt}\sim D_{eff}/r^2$. Both compute from things SSURGO + napthalene tables already give (particle size from texture, $K_d$ from $f_{oc}$, $D_{aq}\approx7.5\times10^{-6}$ cm²/s).
- **(C) Sidestep it** (most practical for the app). You might not need the absolute value, you need to know which side of $B_n\approx1$ you're on. Compute $k_1$, estimate $k_{mt}$ to order-of-magnitude, and report the *regime*, not a precise number. For the ratio-only map, use $f_{oc}$ (SSURGO `om_r`) as a proxy: high organic matter → strong sorption → low $k_{mt}$ → likely low $B_n$ → flag as "bioavailability risk" without a number.

**Caveat:** $B_n$ contains $K_S$, so it is *not* scale-invariant, it needs real measured concentrations. Present it as a regime classifier (fast/slow/mixed), never as a two-sig-fig number.

# 3. Projecting Forward

TBD -- the open question is dependent on what we learn about the APIs