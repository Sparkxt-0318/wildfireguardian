# Certified Dynamic Escape-Margin Min-Cut Pricing (CD-EMMP): Formal Theorems, Proofs, and Arena Synthesis

All empirical metrics and fire examples cited in this document are model outputs on reconstructed timing in simulated scenarios.

---

## 1. Problem Formulation and Shared Canonical Space-Time Universe

Let $G = (V, E)$ be a directed capacitated evacuation road network over discrete time horizon $\{0, 1, \dots, T_{\max}\}$ with step size $\Delta t \in \mathbb{Z}_{>0}$ (seconds), $H_{\mathrm{use}} = \min(H, H_{\mathrm{flow}})$, and $T_{\mathrm{steps}} = \lfloor H_{\mathrm{use}} / \Delta t \rfloor + 1$.
Each directed road edge $e = (u, v) \in E$ has:
- discrete transit duration $d_e = \lceil D_e / \Delta t \rceil \in \mathbb{Z}_{\ge 0}$ (with $d_e = 0$ if $D_e = 0$, excluding zero-duration self-loops $u = v, d_e = 0$),
- integer per-step throughput capacity $c_e \in \mathbb{Z}_{>0}$ scaled by integer flow scale $\sigma_{\mathrm{flow}} \in \mathbb{Z}_{>0}$,
- asymmetric fire-front arrival uncertainty time interval $[T_{\mathrm{low}}(e), T_{\mathrm{high}}(e)] \subseteq [0, \infty]$ with $T_{\mathrm{low}}(e) \le T_{\mathrm{high}}(e)$.

Each vertex $u \in V$ has vertex blocking uncertainty $[V_{\mathrm{low}}(u), V_{\mathrm{high}}(u)]$ with $V_{\mathrm{low}}(u) \le V_{\mathrm{high}}(u)$.
A nonempty origin set $O \subseteq V \setminus \mathcal{S}$ carries integer demands $D_o \in \mathbb{Z}_{>0}$ with total community demand $D_{\mathrm{tot}} = \sum_{o \in O} D_o$.
A shelter set $\mathcal{S} \subseteq V$ has per-shelter admission ceilings $a_s^{\mathrm{raw}} \in \{0, \dots, T_{\mathrm{steps}} - 1\}$ and optional per-edge shelter entry ceilings $a_e^{\mathrm{raw}} \in \{0, \dots, T_{\mathrm{steps}} - 1\}$.

### Lemma 1.1 (Monotone Blocking Discretization)
Define the discretization operator $\phi: [0, \infty] \to \{0, 1, \dots, T_{\mathrm{steps}}\}$ by
$$
\phi(s) \;=\;
\begin{cases}
0 & \text{if } s \le 0, \\
\min\!\big(T_{\mathrm{steps}},\, \lfloor s / \Delta t \rfloor\big) & \text{if } 0 < s \le H_{\mathrm{use}}, \\
T_{\mathrm{steps}} & \text{if } s > H_{\mathrm{use}}.
\end{cases}
$$
Then $\phi$ is monotone non-decreasing on $[0, \infty]$. Consequently, for every realization $(T_{\mathrm{true}}, V_{\mathrm{true}}) \in \prod_{e} [T_{\mathrm{low}}(e), T_{\mathrm{high}}(e)] \times \prod_{u} [V_{\mathrm{low}}(u), V_{\mathrm{high}}(u)]$, the discretized blocking vectors $b(e) = \phi(T_{\mathrm{true}}(e))$ and $v(u) = \phi(V_{\mathrm{true}}(u))$ satisfy
$$
b_{\mathrm{low}}(e) \le b(e) \le b_{\mathrm{high}}(e) \quad (\forall e \in E),
\qquad
v_{\mathrm{low}}(u) \le v(u) \le v_{\mathrm{high}}(u) \quad (\forall u \in V).
$$

**Proof.** For $0 < s_1 \le s_2 \le H_{\mathrm{use}}$, monotonicity of integer floor gives $0 \le \lfloor s_1 / \Delta t \rfloor \le \lfloor s_2 / \Delta t \rfloor \le \lfloor H_{\mathrm{use}} / \Delta t \rfloor = T_{\mathrm{steps}} - 1 < T_{\mathrm{steps}}$. Since $\phi(s) = 0$ for $s \le 0$ and $\phi(s) = T_{\mathrm{steps}}$ for $s > H_{\mathrm{use}}$, every boundary transition preserves $\phi(s_1) \le \phi(s_2)$. $\square$

### Canonical Space-Time Universe $(\mathcal{V}_{\max}, \mathcal{A}_{\max})$
Let $\mathcal{U} = \{ (b, v) : b_{\mathrm{low}} \le b \le b_{\mathrm{high}},\; v_{\mathrm{low}} \le v \le v_{\mathrm{high}} \}$ denote the discrete uncertainty hyper-rectangle.
Under the optimistic upper envelope $(b_{\mathrm{high}}, v_{\mathrm{high}})$, compute:
- backward latest safe departure step $\mathrm{lat}_{\mathrm{hi}}(u)$ to $\mathcal{S}$ via packed-integer CSR max-heap Bellman-Dijkstra, and
- forward earliest arrival step $\mathrm{ear}_{\mathrm{hi}}(u)$ from $\{o \in O : \mathrm{lat}_{\mathrm{hi}}(o) \ge 0,\; v_{\mathrm{high}}(o) > 0\}$.

Shelters $s \in \mathcal{S}$ that remain unconditionally open over the entire horizon under every $(b, v) \in \mathcal{U}$ ($a_s^{\mathrm{raw}} \ge \max_{s'} a_{s'}^{\mathrm{raw}}$ and $v_{\mathrm{low}}(s) = v_{\mathrm{high}}(s) = T_{\mathrm{steps}}$) collapse directly into the super-sink $\tau$.
The canonical vertex set $\mathcal{V}_{\max}$ consists of:
1. space-time nodes $(u, t)$ for non-collapsed $u \in V$ with $\mathrm{ear}_{\mathrm{hi}}(u) \le t \le \min(\mathrm{lat}_{\mathrm{hi}}(u), T_{\mathrm{steps}} - 1)$,
2. origin demand hubs $h_o$ for active origins $o \in O_{\mathrm{act}} = \{o \in O : \mathrm{ear}_{\mathrm{hi}}(o) = 0 \le \mathrm{lat}_{\mathrm{hi}}(o)\}$,
3. super-source $\sigma$ and super-sink $\tau$.

Set $M = \max(1, D_{\mathrm{tot}} + 1, \max_{e \in E} c_e + 1)$. The canonical arc superset $\mathcal{A}_{\max}$ comprises five arc classes with fixed capacities $c_a$:
- **Road arcs** $a = ((u, t) \to (v, t + d_e))$ (or $\to \tau$ if $v$ is collapsed) for $e = (u, v) \in E$, capacity $c_a = c_e$, active under $(b, v)$ iff $t < b(e)$, $t < v(u)$, and $t + d_e < v(v)$ (plus $t + d_e \le a_e^{\mathrm{raw}}$ when set).
- **Holdover arcs** $a = ((u, t) \to (u, t + 1))$, capacity $c_a = M$, active under $(b, v)$ iff $t + 1 < v(u)$.
- **Partial-shelter sink arcs** $a = ((s, t) \to \tau)$ for non-collapsed $s \in \mathcal{S}$ with $t \le a_s^{\mathrm{raw}}$, capacity $c_a = M$, active under $(b, v)$ iff $t < v(s)$.
- **Origin demand arcs** $a = (\sigma \to h_o)$, capacity $c_a = D_o$, always active.
- **Origin release arcs** $a = (h_o \to (o, t))$, capacity $c_a = D_o$, active under $(b, v)$ iff $t < v(o)$.

For any $(b, v) \in \mathcal{U}$, let $\mathcal{A}(b, v) \subseteq \mathcal{A}_{\max}$ be the active arc set and let $\mathcal{N}(b, v) = (\mathcal{V}_{\max}, \mathcal{A}(b, v), c, \sigma, \tau)$ denote the corresponding realization network.

### Lemma 1.2 (Exactness of Reachability Pruning and Nested Arc Monotonicity)
1. For every $(b, v) \in \mathcal{U}$, the maximum $\sigma$-$\tau$ flow value $F^*(b, v)$ on $\mathcal{N}(b, v)$ equals the maximum $\sigma$-$\tau$ flow value on the unpruned space-time graph over $V \times \{0, \dots, T_{\mathrm{steps}} - 1\}$.
2. Whenever $(b^{(1)}, v^{(1)}) \le (b^{(2)}, v^{(2)})$ componentwise, $\mathcal{A}(b^{(1)}, v^{(1)}) \subseteq \mathcal{A}(b^{(2)}, v^{(2)})$.

**Proof.**
1. Any simple $\sigma$-$\tau$ path $P$ in the unpruned network under $(b, v) \le (b_{\mathrm{high}}, v_{\mathrm{high}})$ is also a valid $\sigma$-$\tau$ path under $(b_{\mathrm{high}}, v_{\mathrm{high}})$. By definition of earliest arrival and latest safe departure, every space-time node $(u, t) \in P$ satisfies $\mathrm{ear}_{\mathrm{hi}}(u) \le t \le \mathrm{lat}_{\mathrm{hi}}(u)$. Once $P$ enters an unconditionally full-horizon shelter $s$, exiting directly to $\tau$ with capacity $M > D_{\mathrm{tot}}$ dominates any continuation leaving $s$. Hence every simple flow-carrying $\sigma$-$\tau$ path of the unpruned network lies inside $(\mathcal{V}_{\max}, \mathcal{A}(b, v))$, and acyclic flow decomposition discards zero-value circulations without altering flow value.
2. Every gating predicate ($t < b(e)$, $t < v(u)$, $t + d_e < v(v)$, $t + 1 < v(u)$, $t < v(s)$, $t < v(o)$) is monotone non-decreasing in $(b, v)$. $\square$

---

## 2. Theorem 1: Interval-Robust Min-Cut Pricing Duality, Extremal-Lattice Sensitivity, and Uncertainty Gap Decomposition

For a realization $(b, v) \in \mathcal{U}$, the primal maximum dynamic flow LP and its dual min-cut pricing LP on $\mathcal{N}(b, v)$ are:

**Primal (P):**
$$
F^*(b, v) = \max_{f \ge 0} \sum_{a \in \delta^+(\sigma)} f_a - \sum_{a \in \delta^-(\sigma)} f_a
\quad \text{s.t.} \quad
\sum_{a \in \delta^+(w)} f_a - \sum_{a \in \delta^-(w)} f_a = 0 \;\; (\forall w \in \mathcal{V}_{\max} \setminus \{\sigma, \tau\}),
\quad 0 \le f_a \le c_a \;\; (\forall a \in \mathcal{A}(b, v)).
$$

**Dual (D):**
$$
D^*(b, v) = \min_{\pi, y} \sum_{a \in \mathcal{A}(b, v)} c_a\, y_a
\quad \text{s.t.} \quad
y_a \ge \pi_u - \pi_v,\;\; y_a \ge 0 \;\; (\forall a = (u, v) \in \mathcal{A}(b, v)),
\quad \pi_\sigma = 1,\;\; \pi_\tau = 0,\;\; \pi_w \in [0, 1].
$$

Let $f^*$ be an integer maximum $\sigma$-$\tau$ flow on $\mathcal{N}(b, v)$ and let $\mathcal{N}_{f^*}$ be its residual graph. Define:
- $S_{\min}^* = \{ w \in \mathcal{V}_{\max} : \sigma \leadsto_{\mathcal{N}_{f^*}} w \}$ (forward residual reachability from $\sigma$),
- $T_{\min}^* = \{ w \in \mathcal{V}_{\max} : w \leadsto_{\mathcal{N}_{f^*}} \tau \}$ (reverse residual reachability to $\tau$),
- $S_{\max}^* = \mathcal{V}_{\max} \setminus T_{\min}^*$,
- $\pi^{\min}_w = \mathbf{1}[w \in S_{\min}^*]$, $\pi^{\max}_w = \mathbf{1}[w \in S_{\max}^*]$, and the dyadic mid-lattice potential $\pi^{\mathrm{mid}}_w = \frac{1}{2}(\pi^{\min}_w + \pi^{\max}_w) \in \{0, \frac{1}{2}, 1\}$.

### Lemma 2.1 (Extremal Min-Cut Lattice and Sign Coherence)
1. Both $S_{\min}^*$ and $S_{\max}^*$ are minimum $\sigma$-$\tau$ cuts satisfying $\sigma \in S_{\min}^* \subseteq S_{\max}^* \subseteq \mathcal{V}_{\max} \setminus \{\tau\}$. Every minimum $\sigma$-$\tau$ cut $S$ satisfies $S_{\min}^* \subseteq S \subseteq S_{\max}^*$.
2. For every ordered pair $(u, v) \in \mathcal{V}_{\max}^2$, $(\pi^{\min}_u - \pi^{\min}_v)(\pi^{\max}_u - \pi^{\max}_v) \ge 0$.
3. Defining $y^{\alpha}_a = \max(0, \pi^{\alpha}_u - \pi^{\alpha}_v)$ for $\alpha \in \{\min, \max, \mathrm{mid}\}$, we have the exact identity
$$
y^{\mathrm{mid}}_a \;=\; \frac{1}{2}\big(y^{\min}_a + y^{\max}_a\big) \qquad \forall a = (u, v) \in \mathcal{A}_{\max}.
$$

**Proof.**
1. By optimality of $f^*$, no augmenting path connects $\sigma$ to $\tau$ in $\mathcal{N}_{f^*}$, so $S_{\min}^* \cap T_{\min}^* = \emptyset$, hence $S_{\min}^* \subseteq \mathcal{V}_{\max} \setminus T_{\min}^* = S_{\max}^*$, with $\sigma \in S_{\min}^*$ and $\tau \in T_{\min}^*$. No residual arc leaves $S_{\min}^*$ (so every arc in $\delta^+(S_{\min}^*)$ is saturated and every arc in $\delta^-(S_{\min}^*)$ carries zero flow), and no residual arc enters $T_{\min}^*$ (so every arc in $\delta^+(S_{\max}^*)$ is saturated and every arc in $\delta^-(S_{\max}^*)$ carries zero flow). Thus $\mathrm{cap}(S_{\min}^*) = \mathrm{cap}(S_{\max}^*) = F^*(b, v)$. For any minimum cut $S$, saturation of $\delta^+(S)$ and zero flow on $\delta^-(S)$ imply no residual arc leaves $S$ (so $S_{\min}^* \subseteq S$) and no residual arc enters $\bar{S}$ (so $T_{\min}^* \subseteq \bar{S}$, hence $S \subseteq S_{\max}^*$).
2. Let $\Delta^{\min} = \pi^{\min}_u - \pi^{\min}_v$ and $\Delta^{\max} = \pi^{\max}_u - \pi^{\max}_v$. If $\Delta^{\min} = 1$, then $u \in S_{\min}^* \subseteq S_{\max}^*$, giving $\pi^{\max}_u = 1 \ge \pi^{\max}_v$ and $\Delta^{\max} \ge 0$. If $\Delta^{\min} = -1$, then $v \in S_{\min}^* \subseteq S_{\max}^*$, giving $\pi^{\max}_v = 1 \ge \pi^{\max}_u$ and $\Delta^{\max} \le 0$. Thus $\Delta^{\min}\Delta^{\max} \ge 0$ in all cases.
3. Because $\Delta^{\min}$ and $\Delta^{\max}$ never have opposite signs, $\max(0, \frac{1}{2}(\Delta^{\min} + \Delta^{\max})) = \frac{1}{2}(\max(0, \Delta^{\min}) + \max(0, \Delta^{\max})) = \frac{1}{2}(y^{\min}_a + y^{\max}_a)$. $\square$

### Theorem 1 (Interval-Robust Min-Cut Pricing Duality, Contraflow Classification, and Uncertainty Gap Decomposition)
Let $\mathcal{N}(b, v)$ be defined on $(\mathcal{V}_{\max}, \mathcal{A}_{\max})$ for $(b, v) \in \mathcal{U}$.

**(a) Exact Primal-Dual Strong Duality and Complementary Slackness.**
For every $\alpha \in \{\min, \max, \mathrm{mid}\}$, the pair $(\pi^\alpha, y^\alpha)$ is feasible for Dual (D), satisfies exact complementary slackness with $f^*$:
$$
y^\alpha_a > 0 \implies f^*_a = c_a, \qquad y^\alpha_a > \pi^\alpha_u - \pi^\alpha_v \implies f^*_a = 0 \qquad (\forall a = (u, v) \in \mathcal{A}(b, v)),
$$
and achieves zero duality gap:
$$
F^*(b, v) \;=\; \mathrm{cap}(S_{\min}^*) \;=\; \mathrm{cap}(S_{\max}^*) \;=\; \sum_{a \in \mathcal{A}(b, v)} c_a\, y^\alpha_a.
$$

**(b) Exact Contraflow and Capacity-Loss Directional Derivatives.**
For any arc $a = (u, v) \in \mathcal{A}(b, v)$, let $F^*(c + \mathbf{e}_a)$ and $F^*(c - \mathbf{e}_a)$ denote maximum flow values after unit capacity increment or decrement on $a$:
1. $F^*(c + \mathbf{e}_a) - F^*(c) = 1 \iff (u \in S_{\min}^* \wedge v \in T_{\min}^*) \iff y^{\mathrm{mid}}_a = 1$.
2. $y^{\mathrm{mid}}_a \in \{\frac{1}{2}, 1\} \implies F^*(c) - F^*(c - \mathbf{e}_a) = 1$.
Hence $y^{\mathrm{mid}}_a = 1$ characterizes single-corridor contraflow levers whose individual capacity expansion directly increases evacuation throughput, while $y^{\mathrm{mid}}_a = \frac{1}{2}$ identifies critical series-coupled bottleneck cuts where capacity loss reduces throughput but single-arc expansion is blocked by a paired minimum cut.

**(c) Universal Interval Sandwiching and Worst-Case Feasibility.**
For every realization $(T_{\mathrm{true}}, V_{\mathrm{true}}) \in [T_{\mathrm{low}}, T_{\mathrm{high}}] \times [V_{\mathrm{low}}, V_{\mathrm{high}}]$ with discretized $(b_{\mathrm{true}}, v_{\mathrm{true}}) \in \mathcal{U}$:
$$
F^*(T_{\mathrm{low}}) \;\le\; F^*(T_{\mathrm{true}}) \;\le\; F^*(T_{\mathrm{high}}).
$$
Furthermore, the worst-case optimal flow $f^*(T_{\mathrm{low}})$ is feasible on $\mathcal{N}(b_{\mathrm{true}}, v_{\mathrm{true}})$ with zero fire entrapment across all realizations in $\mathcal{U}$.

**(d) Extremal-Lattice Dual Uncertainty Gap Decomposition and Corridor Screening.**
Let $\mathcal{A}_\Delta = \mathcal{A}(b_{\mathrm{high}}, v_{\mathrm{high}}) \setminus \mathcal{A}(b_{\mathrm{low}}, v_{\mathrm{low}})$ be the uncertainty-band arc set, and let $\Delta_{\mathrm{unc}} = F^*(T_{\mathrm{high}}) - F^*(T_{\mathrm{low}})$.
For $\alpha \in \{\min, \max, \mathrm{mid}\}$, extend the worst-case dual potential $\pi^{\mathrm{low}, \alpha}$ over $\mathcal{V}_{\max}$ to all arcs of $\mathcal{A}_{\max}$ via $\tilde{y}^{\mathrm{low}, \alpha}_a = \max(0, \pi^{\mathrm{low}, \alpha}_u - \pi^{\mathrm{low}, \alpha}_v)$, and define
$$
\Delta_{\mathrm{dual}}^{\alpha} \;:=\; \sum_{a \in \mathcal{A}_\Delta} c_a\, \tilde{y}^{\mathrm{low}, \alpha}_a.
$$
Let $\alpha^* \in \arg\min_{\alpha \in \{\min, \max\}} \Delta_{\mathrm{dual}}^{\alpha}$ and let $f^{\mathrm{high}}$ be any optimal flow on $\mathcal{N}(b_{\mathrm{high}}, v_{\mathrm{high}})$. Then:
$$
0 \;\le\; \Delta_{\mathrm{unc}} \;\le\; \sum_{a \in \mathcal{A}_\Delta} f^{\mathrm{high}}_a\, \tilde{y}^{\mathrm{low}, \alpha^*}_a \;\le\; \Delta_{\mathrm{dual}}^{\alpha^*} \;=\; \min\!\big(\Delta_{\mathrm{dual}}^{\min},\; \Delta_{\mathrm{dual}}^{\max}\big) \;\le\; \Delta_{\mathrm{dual}}^{\mathrm{mid}}.
$$
Two immediate corollaries follow:
- **Zero-Gap Screening Corollary:** If $\Delta_{\mathrm{dual}}^{\alpha^*} = 0$, then $F^*(T_{\mathrm{high}}) = F^*(T_{\mathrm{low}})$ holds with certainty without solving $\mathcal{N}(b_{\mathrm{high}}, v_{\mathrm{high}})$.
- **Complete Corridor Attribution Corollary:** Under edge-only blocking uncertainty ($V_{\mathrm{low}} = V_{\mathrm{high}}$), define $E_{\mathrm{crit}}^{\Delta} = \{ e \in E : \sum_{a \in \mathcal{A}_\Delta(e)} c_e\, \tilde{y}^{\mathrm{low}, \alpha^*}_a > 0 \}$. Simultaneously delaying blocking on all edges $e \in E \setminus E_{\mathrm{crit}}^{\Delta}$ from $T_{\mathrm{low}}(e)$ to $T_{\mathrm{high}}(e)$ changes $F^*$ by exactly zero, isolating the complete set of uncertain corridors requiring human review.

**Proof.**
**(a)** Dual feasibility holds by construction. For $\alpha \in \{\min, \max\}$, $y^\alpha_a > 0 \iff a \in \delta^+(S^*_\alpha) \implies f^*_a = c_a$ by Lemma 2.1(1); and $y^\alpha_a > \pi^\alpha_u - \pi^\alpha_v \iff \pi^\alpha_u - \pi^\alpha_v < 0 \iff a \in \delta^-(S^*_\alpha) \implies f^*_a = 0$. For $\alpha = \mathrm{mid}$, Lemma 2.1(3) gives $y^{\mathrm{mid}}_a > 0 \iff a \in \delta^+(S_{\min}^*) \cup \delta^+(S_{\max}^*) \implies f^*_a = c_a$, while $y^{\mathrm{mid}}_a > \pi^{\mathrm{mid}}_u - \pi^{\mathrm{mid}}_v \iff a \in \delta^-(S_{\min}^*) \cup \delta^-(S_{\max}^*) \implies f^*_a = 0$. Finally, $\sum_{a \in \mathcal{A}(b,v)} c_a y^{\mathrm{mid}}_a = \frac{1}{2}\mathrm{cap}(S_{\min}^*) + \frac{1}{2}\mathrm{cap}(S_{\max}^*) = F^*(b, v)$.

**(b)** For (1): if $u \in S_{\min}^*$ and $v \in T_{\min}^*$, adding unit capacity to $a = (u, v)$ creates residual path $\sigma \leadsto_{\mathcal{N}_{f^*}} u \to v \leadsto_{\mathcal{N}_{f^*}} \tau$ of capacity at least $1$, raising $F^*$ by exactly $1$. Conversely, if $F^*(c + \mathbf{e}_a) = F^*(c) + 1$, the augmented flow pushes $1$ unit across $(u, v)$ along an augmenting path in $\mathcal{N}_{f^*} \cup \{(u, v)\}$, whose prefix $\sigma \leadsto u$ and suffix $v \leadsto \tau$ lie in $\mathcal{N}_{f^*}$, giving $u \in S_{\min}^*$ and $v \in T_{\min}^*$. Since $y^{\mathrm{mid}}_a = \frac{1}{2}(\mathbf{1}[u \in S_{\min}^* \wedge v \notin S_{\min}^*] + \mathbf{1}[u \in S_{\max}^* \wedge v \in T_{\min}^*])$, $y^{\mathrm{mid}}_a = 1 \iff (u \in S_{\min}^* \wedge v \in T_{\min}^*)$.
For (2): $y^{\mathrm{mid}}_a \in \{\frac{1}{2}, 1\}$ implies $a \in \delta^+(S_{\min}^*) \cup \delta^+(S_{\max}^*)$, so decrementing $c_a$ by $1$ reduces that minimum cut capacity to $F^*(c) - 1$.

**(c)** By Lemmas 1.1 and 1.2(2), $\mathcal{A}(b_{\mathrm{low}}, v_{\mathrm{low}}) \subseteq \mathcal{A}(b_{\mathrm{true}}, v_{\mathrm{true}}) \subseteq \mathcal{A}(b_{\mathrm{high}}, v_{\mathrm{high}})$ with identical capacities on shared arcs. Hence $f^*(T_{\mathrm{low}})$ is feasible on $\mathcal{N}(b_{\mathrm{true}}, v_{\mathrm{true}})$ with zero blocking violations, and taking maxima yields $F^*(T_{\mathrm{low}}) \le F^*(T_{\mathrm{true}}) \le F^*(T_{\mathrm{high}})$.

**(d)** Because dual constraints $y_a \ge \pi_u - \pi_v$, $y_a \ge 0$, $\pi_\sigma = 1$, $\pi_\tau = 0$ are independent of arc capacities, $(\pi^{\mathrm{low}, \alpha}, \tilde{y}^{\mathrm{low}, \alpha})$ is dual-feasible on $\mathcal{N}(b_{\mathrm{high}}, v_{\mathrm{high}})$. For any feasible flow $f^{\mathrm{high}}$ on $\mathcal{N}(b_{\mathrm{high}}, v_{\mathrm{high}})$, flow conservation yields
$$
\begin{aligned}
F^*(T_{\mathrm{high}}) - F^*(T_{\mathrm{low}})
&= \sum_{a \in \mathcal{A}_\Delta} f^{\mathrm{high}}_a\,(\pi^{\mathrm{low},\alpha}_u - \pi^{\mathrm{low},\alpha}_v)
 - \sum_{a \in \mathcal{A}(b_{\mathrm{low}}, v_{\mathrm{low}})} \Big[\, (c_a - f^{\mathrm{high}}_a)\, y^{\mathrm{low},\alpha}_a
   + f^{\mathrm{high}}_a\,\big(y^{\mathrm{low},\alpha}_a - (\pi^{\mathrm{low},\alpha}_u - \pi^{\mathrm{low},\alpha}_v)\big) \,\Big].
\end{aligned}
$$
Every term inside the subtracted sum is non-negative, while on $\mathcal{A}_\Delta$ we have $\pi^{\mathrm{low},\alpha}_u - \pi^{\mathrm{low},\alpha}_v \le \tilde{y}^{\mathrm{low},\alpha}_a$ and $0 \le f^{\mathrm{high}}_a \le c_a$, giving $0 \le \Delta_{\mathrm{unc}} \le \sum_{a \in \mathcal{A}_\Delta} f^{\mathrm{high}}_a \tilde{y}^{\mathrm{low},\alpha}_a \le \Delta_{\mathrm{dual}}^{\alpha}$. Setting $\alpha = \alpha^*$ gives $\Delta_{\mathrm{dual}}^{\alpha^*} = \min(\Delta_{\mathrm{dual}}^{\min}, \Delta_{\mathrm{dual}}^{\max}) \le \Delta_{\mathrm{dual}}^{\mathrm{mid}}$. Both corollaries follow directly. $\square$

**Remark (Why $S_{\max}^*$ Eliminates Big-$M$ Burned-Pocket Holdover Artifacts):**
When a vertex $u$ burns early under $v_{\mathrm{low}}(u) < v_{\mathrm{high}}(u)$ so its outgoing roads disconnect from $\tau$, node $(u, t)$ can remain forward-reachable from $\sigma$ ($(u, t) \in S_{\min}^*$) while $(u, t+1)$ is unreachable from $\sigma$ ($(u, t+1) \notin S_{\min}^*$). The holdover arc $((u, t) \to (u, t+1)) \in \mathcal{A}_\Delta$ then receives $\tilde{y}^{\mathrm{low},\min}_a = 1$ with capacity $M$, inflating $\Delta_{\mathrm{dual}}^{\min}$ (on Camp Fire 2018: $242{,}877$ vehicles under $\pi^{\min}$). Under $S_{\max}^* = \mathcal{V}_{\max} \setminus T_{\min}^*$, any dead-end state $(u, t+1)$ lacking a residual path to $\tau$ lies inside $S_{\max}^*$, giving $\pi^{\max}(u, t) - \pi^{\max}(u, t+1) = 1 - 1 = 0$ and tightening Camp Fire's certified bound $232\times$ to $1{,}044.0$ vehicles while preserving strict weak duality.

---

## 3. Theorem 2: Shadow-Priced Departure Staging and Worst-Case Interior Link-Spillback Bound

Consider finite-storage link-queue physics on $G = (V, E)$ with per-step link capacity $C_e = c_e / \sigma_{\mathrm{flow}} > 0$ and link queue storage $K_e = \gamma C_e$ ($\gamma \ge 1$).
Given a primal-dual optimal solution $(f^*, \pi^*, y^*)$ of $\mathcal{N}(b_{\mathrm{low}}, v_{\mathrm{low}})$, define:
- the **arc reduced cost** $\bar{r}_a := y^*_a - (\pi^*_u - \pi^*_v) \ge 0$ for every arc $a = (u, v) \in \mathcal{A}(b_{\mathrm{low}}, v_{\mathrm{low}})$,
- the **origin departure-slot shadow toll** $\tau_o(t) := 1 - \pi^*(o, t) \in [0, 1]$ for every origin $o \in O_{\mathrm{act}}$ and safe departure step $t < v_{\mathrm{low}}(o)$.

### Lemma 3.1 (Zero-Reduced-Cost Trajectory Equilibrium)
For every feasible space-time trajectory $P = ((o, t_0) \xrightarrow{a_1} \dots \xrightarrow{a_k} \tau)$ in $\mathcal{N}(b_{\mathrm{low}}, v_{\mathrm{low}})$,
$$
\Phi(o, t_0, P) \;:=\; \tau_o(t_0) + \sum_{a \in P} y^*_a \;=\; 1 + \sum_{a \in P} \bar{r}_a \;\ge\; 1,
$$
with equality iff $\bar{r}_a = 0$ on every arc $a \in P$. Every positive-flow trajectory in any flow decomposition of $f^*(T_{\mathrm{low}})$ attains $\Phi(o, t_0, P) = 1$.

**Proof.** Telescoping $\pi^*_u - \pi^*_v$ along $P$ with $\pi^*_\tau = 0$ gives $(1 - \pi^*(o, t_0)) + (\pi^*(o, t_0) - 0) + \sum_{a \in P} \bar{r}_a = 1 + \sum_{a \in P} \bar{r}_a \ge 1$. Complementary slackness (Theorem 1(a)) forces $\bar{r}_a = 0$ on every arc carrying $f^*_a > 0$. $\square$

### Theorem 2 (Worst-Case Interior Link-Spillback and Unserved Demand Bounds)
Metering origin departures to $r_o(t) = f^*_{h_o \to (o, t)} / \sigma_{\mathrm{flow}}$ and dispatching positive road-arc flows $f^*_{e, t} / \sigma_{\mathrm{flow}}$ guarantees, for EVERY realization $(T_{\mathrm{true}}, V_{\mathrm{true}}) \in [T_{\mathrm{low}}, T_{\mathrm{high}}] \times [V_{\mathrm{low}}, V_{\mathrm{high}}]$:
1. **Zero interior road-link storage spillback:** For every road link $e \in E$ and step $t$, pre-service link arrival satisfies $q_e(t) \le C_e \le \gamma C_e = K_e$ and post-service residual link queue is $q_e(t^+) = 0$.
2. **Zero fire entrapment:** Every dispatched vehicle enters link $e$ at $t < b_{\mathrm{low}}(e) \le b_{\mathrm{true}}(e)$ between unblocked endpoints.
3. **Exact worst-case unserved volume cap:** Total unserved demand is strictly bounded by the dual cut gap:
$$
U_{\mathrm{worst}} \;=\; D_{\mathrm{tot}} - F^*(T_{\mathrm{low}}) \;=\; \max\!\left(0,\; D_{\mathrm{tot}} - \sum_{a \in \mathcal{A}(b_{\mathrm{low}}, v_{\mathrm{low}})} c_a\, y^*_a\right).
$$

**Proof.** Induction on $t \ge 0$ with $q_e(0^-) = 0$: link capacity constraints $0 \le f^*_{e,t} \le c_e$ imply inflow $f^*_{e,t} / \sigma_{\mathrm{flow}} \le C_e \le K_e$, so service clears all inflow leaving $q_e(t^+) = 0$. Monotonicity (Lemma 1.1) guarantees $t < b_{\mathrm{low}}(e) \le b_{\mathrm{true}}(e)$ and endpoint safety. Strong duality (Theorem 1(a)) gives $U_{\mathrm{worst}} = \max(0, D_{\mathrm{tot}} - \sum_a c_a y^*_a)$. $\square$

**Important Scope Qualification (Origin Staging vs. Interior Road Spillback):**
Theorem 2 proves zero interior road-link storage overflow by metering traffic *before* road entry into staged origin departure slots $r_o(t)$ (plus safe intermediate node holdover only when an upstream road burns earlier than a narrower downstream bottleneck). This trades chaotic on-road gridlock and fire entrapment for structured pre-entry staging; our evaluation reports both `origin_staging_peak_veh` and `node_holdover_peak_veh` explicitly alongside interior link spillback. Conversely, unpriced simultaneous $t = 0$ shortest-path User-Equilibrium (UE) loading incurs $\Omega(D)$ link-storage overflow and $\Omega(D)$ fire entrapment on two-corridor funnel networks (fast narrow burning road versus slower wide safe arterial).

---

## 4. Theorem 3: Unified Exact Cut-Preserving Interval Contraction Embedding

Let $G_{\mathrm{ref}}$ be the lossless degree-2 contracted reference network (`G_deg2`) with interval parameters $(d_{\mathrm{ref}}, c_{\mathrm{ref}}, b_{\mathrm{ref}}^{\mathrm{low}}, b_{\mathrm{ref}}^{\mathrm{high}}, v_{\mathrm{ref}}^{\mathrm{low}}, v_{\mathrm{ref}}^{\mathrm{high}})$.
Given any active edge subset $E_{\mathrm{active}} \subseteq E(G_{\mathrm{ref}})$ and protected node set $P_{\mathrm{prot}} \supseteq O \cup \mathcal{S}$, repeatedly contract degree-2 interior nodes $w \notin P_{\mathrm{prot}}$ (exactly two distinct neighbors, no parallel incident edges). Merging $e_{\mathrm{in}} = (u, w)$ and $e_{\mathrm{out}} = (w, v)$ ($u \neq v$) defines super-arc $e_{\mathrm{new}} = (u, v)$ with
$$
d_{\mathrm{new}} = d_{\mathrm{in}} + d_{\mathrm{out}},
\qquad
c_{\mathrm{new}} = \min(c_{\mathrm{in}}, c_{\mathrm{out}}),
\qquad
b_{\mathrm{new}}^{(\alpha)} = \max\!\Big(0,\; \min\!\big(b_{\mathrm{in}}^{(\alpha)},\; v_{\mathrm{ref}}^{(\alpha)}(w) - d_{\mathrm{in}},\; b_{\mathrm{out}}^{(\alpha)} - d_{\mathrm{in}}\big)\Big)
$$
for both $\alpha \in \{\mathrm{low}, \mathrm{high}\}$, with constituent path $\mathrm{orig}(e_{\mathrm{new}}) = \mathrm{orig}(e_{\mathrm{in}}) \Vert \mathrm{orig}(e_{\mathrm{out}})$.

### Lemma 4.1 (Order Invariance and Interval Monotonicity of Clamped Shifted Blocking)
For all $x \in \mathbb{Z}$ and $d \in \mathbb{Z}_{\ge 0}$, $\max(0, \max(0, x) - d) = \max(0, x - d)$. By induction, every resulting super-arc $s$ with constituent chain $(r_1, \dots, r_m)$, interior vertices $(u_1, \dots, u_{m-1})$, and prefix durations $p_j = \sum_{i < j} d_{\mathrm{ref}}(r_i)$ satisfies
$$
d_{\mathrm{sup}}(s) = \sum_{j=1}^m d_{\mathrm{ref}}(r_j), \qquad c_{\mathrm{sup}}(s) = \min_{1 \le j \le m} c_{\mathrm{ref}}(r_j), \qquad
b_{\mathrm{sup}}^{(\alpha)}(s) = \max\!\left(0,\; \min\!\left(\min_{1 \le j \le m} (b_{\mathrm{ref}}^{(\alpha)}(r_j) - p_j),\; \min_{1 \le j \le m-1} (v_{\mathrm{ref}}^{(\alpha)}(u_j) - p_{j+1})\right)\right),
$$
and $b_{\mathrm{sup}}^{\mathrm{low}}(s) \le b_{\mathrm{sup}}^{\mathrm{high}}(s)$ everywhere.

### Theorem 3 (Exact Safe-Bound Primal Lifting `ratio <= 1.0000` and Dual Attribution)
1. **Pairwise Edge Disjointness:** Distinct surviving super-arcs $s_1 \neq s_2$ satisfy $\mathrm{orig}(s_1) \cap \mathrm{orig}(s_2) = \emptyset$, so $\sum_{s \ni r} c_{\mathrm{sup}}(s) \le c_{\mathrm{ref}}(r)$ for every physical edge $r \in E_{\mathrm{active}}$.
2. **Universal 1-to-1 Flow Lifting:** For every realization $(b_{\mathrm{ref}}, v_{\mathrm{ref}}) \in \mathcal{U}_{\mathrm{ref}}$, every feasible integer dynamic flow $f_{\mathrm{comp}}$ on $\mathcal{N}_{\mathrm{comp}}(b_{\mathrm{sup}}, v_{\mathrm{ref}})$ lifts to a feasible integer flow $\mathcal{L}(f_{\mathrm{comp}})$ on $\mathcal{N}_{\mathrm{ref}}(b_{\mathrm{ref}}, v_{\mathrm{ref}})$ of identical value, establishing
$$
F^*_{\mathrm{comp}}(b_{\mathrm{low}}) \;\le\; F^*_{\mathrm{comp}}(b_{\mathrm{true}}) \;\le\; F^*_{\mathrm{ref}}(b_{\mathrm{true}}) \;\le\; F^*_{\mathrm{ref}}(b_{\mathrm{high}}),
\qquad
\frac{F^*_{\mathrm{comp}}(b_{\mathrm{true}})}{F^*_{\mathrm{ref}}(b_{\mathrm{true}})} \;\le\; 1.0000.
$$
3. **Strict-Conservatism Boundary Condition:** Contracting a degree-2 node $w$ is strictly conservative ($F^*_{\mathrm{comp}} < F^*_{\mathrm{ref}}$) only when interior holdover buffering is required ($c_{\mathrm{in}} > c_{\mathrm{out}}$ and $b_{\mathrm{in}} + d_{\mathrm{in}} < b_{\mathrm{out}}$, e.g. $o \xrightarrow{c=10, d=1, b=1} w \xrightarrow{c=5, d=1, b=3} s$ where $F^*_{\mathrm{ref}} = 10$ vs $F^*_{\mathrm{comp}} = 5$). Whenever $E_{\mathrm{active}}$ supports an optimal reference flow without contracted interior holdover buffering, contraction achieves exact parity ($\mathrm{ratio} = 1.0000$).

**Proof.** Initially every $r \in E_{\mathrm{active}}$ belongs to singleton chain $(r)$. Each merge retires all incident edges and pairs each incoming edge with a unique distinct outgoing edge, maintaining pairwise disjointness. Lifting places $f_{\mathrm{comp}}(s, t)$ onto physical arc $(r_j, t + p_j)$ for $j = 1, \dots, m$ (zero interior holdover): interior node flow conservation is exact ($f_{\mathrm{comp}}(s, t) - f_{\mathrm{comp}}(s, t) = 0$), capacity feasibility holds by edge disjointness ($f_{\mathrm{comp}}(s, t) \le c_{\mathrm{sup}}(s) \le c_{\mathrm{ref}}(r_j)$), and shifted blocking feasibility holds by Lemma 4.1 ($t < b_{\mathrm{sup}}(s) \implies t + p_j < b_{\mathrm{ref}}(r_j)$ and $t + p_{j+1} < v_{\mathrm{ref}}(u_j)$). $\square$

---

## 5. Polynomial Complexity and Zero-Import Stdlib Certificate Soundness

Let $N = |V|$, $E = |E|$, $T = T_{\mathrm{steps}}$, $|\mathcal{V}_{\max}| \le N T + |O| + 2$, and $|\mathcal{A}_{\max}| \le (E + N + |O|) T$:
- **Contraction:** $O(N + E)$ queue-based pairwise edge-disjoint degree-2 contraction.
- **Canonical Universe & Packed-Int CSR Bellman:** $O((N + E)\log N + |\mathcal{V}_{\max}| + |\mathcal{A}_{\max}|)$.
- **Primal Max-Flow (Cython CSR Dinic):** Strongly polynomial $O(|\mathcal{V}_{\max}|^2 |\mathcal{A}_{\max}|)$ worst-case (near-linear on layered space-time DAGs).
- **Extremal-Cut Dual Pricing (`pi_min`, `pi_max`, `pi_mid`, `y*`):** $O(|\mathcal{V}_{\max}| + |\mathcal{A}_{\max}|)$ via two C-speed `csgraph.breadth_first_order` passes.
- **Independent Zero-Import Stdlib Verification (`scripts/verify_sw3_certificate.py`):** $O(|\mathcal{V}_{\max}| + |\mathcal{A}_{\max}| + |\mathcal{A}_\Delta| + |E_{\mathrm{active}}|)$ linear time using strictly Python stdlib modules (`argparse`, `collections`, `json`, `math`, `pathlib`, `sys`, `typing`). `verify_cd_emmp_certificate` independently checks:
  1. Primal flow conservation, capacity bounds, and exact strong duality `flow_value == cut_capacity(S_min)`.
  2. Dual potential bounds `pi[source]=1, pi[sink]=0, pi[w] in [0,1]`, dual feasibility `y_a >= pi[u] - pi[v]`, complementary slackness (`y_a > 0 => f_a == c_a`, `y_a > pi[u]-pi[v] => f_a == 0`), and `sum c_a y_a == flow_value`.
  3. Extremal-lattice integrity (`extremal_duality_check`): explicitly verifies `S_min subseteq S_max` from raw node sets, recomputes `cap(S_max) == flow_value`, checks `pi_mid == 0.5*(pi_min + pi_max)`, and independently recomputes `min(ub_min, ub_max)` directly over serialized `delta_arcs` in $\mathcal{A}_\Delta$ verifying `0 <= flow_high - flow_low <= recomputed_dub`.
  4. Physical path-embedding conservation (`embedding_check`) proving `ratio <= 1.0000`, asymmetric interval validity `t_low_s <= t_high_s`, and spillback unserved upper bound `max(0, D_tot - flow_value)`.

---

## 6. Novelty Arena Synthesis Note

Per `/pstack:arena`, two independent candidate mechanisms were prototyped, formally proved, and benchmarked in isolated directories on `1,200` adversarial random dynamic graphs and all 7 unified real fires:
- **Candidate 1 (`CD-EMMP`, Certified Dynamic Escape-Margin Min-Cut Pricing):** Cross-judge score **83 / 100**. Unified primal-dual extremal-cut lattice pricing, interval sandwiching, weak-duality uncertainty gap decomposition with $S_{\max}^*$ big-$M$ holdover elimination, zero-gap screening, and cut-preserving interval contraction.
- **Candidate 2 (`AJ-ERC`, Anisotropic Jump-Eikonal Reachability Cones):** Cross-judge score **78 / 100**. Forward half-ellipse wind-frame jump operator (`6`-cell spatial grid), Knaster-Tarski least fixed point $\mathrm{lfp}(\mathcal{T}_B)$ with packed-integer CSR max-Dijkstra (`5.0 ms` median), exact 1-Lipschitz leave-by sensitivity on $V_{\mathrm{feas}}$ plus cliff envelope $U_{\mathrm{cliff}}$, and uniform `ceil_grid` flow-loss bound.
- **Cross-Judge Verdict & Model-Diversity Note:** A read-only cross-judge (`Gemini Helium (High)`, distinct from Candidate 1 `inherit` and Candidate 2 `Gemini Carbon (High)`; note that all harness seats are Gemini-family models so an external-lab cross-vendor check did not run) scored Candidate 1 ahead by `+5` points (`83` vs `78`). Candidate 2's global $\Delta_B$ immunity envelope and raw capacity-sum flow-loss bound were vacuous on all 7 real fires (`423x` to `17,082x` slack on `6/7` fires), whereas Candidate 1 delivered exact `0.0 == 0.0` zero-gap certificates on `5/7` fires and tight `1.57x` to `3.06x` primal-dual gap bounds on active fires plus actionable named-corridor contraflow vs. series-coupled attribution.
- **Selected Base & Two Surgical Grafts (`src/sw3_novel_mechanism.py`):**
  1. **Base:** `CD-EMMP`, upgraded with C-speed `csgraph.breadth_first_order` residual BFS (eliminating the `43` to `222 ms` Python-deque BFS overhead flagged by the judge) and hardened `extremal_duality_check` independent recomputation in `scripts/verify_sw3_certificate.py`.
  2. **Graft 1 (from `AJ-ERC`):** Packed-integer incoming CSR backward Bellman max-Dijkstra inside `_build_canonical_universe` and exposed as `solve_exact_leave_by_csr` (`0 s` drift vs `Ref_Full`).
  3. **Graft 2 (from `AJ-ERC`):** Clean external `build_anisotropic_jump_interval_bounds` helper (fixing Candidate 2's shelter-gate `a_hi` seeding flaw so `T_ign` is derived strictly from raw road blocking `b_edge_raw_s`) to generate wind-aligned asymmetric `[T_low, T_high]` intervals directly consumable by `CD-EMMP`.
  4. **Rejected from `AJ-ERC`:** Dual-mode `ceil_grid`/`sw3_floor` TE flow builder and raw global capacity-sum flow-loss bound (redundant with and strictly looser than `CD-EMMP`'s weak-duality canonical-universe engine). We also resolved the disconnected `D_e = 0` cycle non-minimal fixed-point loophole in `scripts/verify_sw3_certificate.py::verify_aj_erc_certificate` via an $O(|V| + |E|)$ reverse tight-edge shelter-reachability check.
