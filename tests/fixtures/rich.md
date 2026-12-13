## Overview

An invariant set constrains the trajectory. See [[Invariant Sets]].

## Paper Analysis

```ad-def
title: Definition: Sublevel set

$$
\mathcal{F}(t)=\{x : V(t,x)\leq\rho(t)\}
$$
```

> [!note] Boundary condition
> With $\dot{x}=f(x)$ the following assumptions matter.
>
> > [!example] A nested observation
> > The derivative is taken along the trajectory.

| Symbol | Meaning |
| --- | --- |
| $V$ | Certificate |

1. Evaluate the certificate.

   ```python
   inside = V(t, x) <= rho(t)
   ```
