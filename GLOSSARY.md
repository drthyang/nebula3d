# NEBULA3D

The words NEBULA3D uses for preparing a single-crystal diffuse-scattering volume for a 3D-ΔPDF: removing the Bragg peaks, filling the holes, and transforming what is left.

## Language

### The Bragg punch

**Footprint**:
The region in hkl that a Bragg peak's punch takes, around a node or a found peak.
_Avoid_: Punch shape, punch ellipsoid

**Footprint kind**:
Which rule sized a footprint: the learned profile, the peak's own width, or its fitted covariance.
_Avoid_: Punch mode

**Node ellipsoid**:
The resolution ellipsoid at a node, in the punch frame.
_Avoid_: Base ellipsoid, resolution punch

**Reach**:
Where a peak's Gaussian falls to `profile_n_sigma` × the noise.
_Avoid_: Tail length

**Cap**:
The upper bound on a peak's reach, `profile_max_radius_q`: it limits how far the tail of a bright, narrow peak is followed. It does not bound a peak's own half width or the node ellipsoid: a peak wider than twice the cap is punched to its half width, and under the profile footprint a cap set below the node ellipsoid's radii gives way to them.
_Avoid_: Ceiling, maximum radius

**Margin**:
The guard added to a footprint's radii, in Å⁻¹.
_Avoid_: Padding, guard band

**H guard**:
The clip that keeps a footprint within a set distance of its node's integer-H plane.
_Avoid_: H clip, plane guard

**Hole**:
A footprint as the tail sweep finds it already cut.
_Avoid_: Punch, cavity
