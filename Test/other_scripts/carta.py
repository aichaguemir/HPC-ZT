import matplotlib.pyplot as plt
import numpy as np

# Create the step function
rho = np.array([0.0, 0.12, 0.12, 0.40, 0.40, 0.80, 0.80, 1.0])
action = np.array([0, 0, 1, 1, 2, 2, 3, 3])  # 0=Allow, 1=Flag, 2=MFA, 3=Block

# Create figure
fig, ax = plt.subplots(figsize=(6, 4))

# Plot step function
ax.step(rho, action, where='post', linewidth=2.5, color='darkblue')

# Labels
ax.set_xlabel('Risk Score (ρ)', fontsize=12)
ax.set_ylabel('Enforcement Action', fontsize=12)

# Y-axis labels
ax.set_yticks([0, 1, 2, 3])
ax.set_yticklabels(['Allow', 'Flag', 'MFA', 'Block'], fontsize=10)

# X-axis labels
ax.set_xticks([0.0, 0.12, 0.40, 0.80, 1.0])
ax.set_xticklabels(['0.0', 'τ₁=0.12', 'τ₂=0.40', 'τ₃=0.80', '1.0'], fontsize=9)

# Add dashed vertical lines at thresholds
ax.axvline(x=0.12, color='red', linestyle='--', alpha=0.5)
ax.axvline(x=0.40, color='red', linestyle='--', alpha=0.5)
ax.axvline(x=0.80, color='red', linestyle='--', alpha=0.5)
# Grid
ax.grid(True, alpha=0.3)

plt.tight_layout()
plt.savefig('carta_thresholds.png', dpi=300, bbox_inches='tight')
print("Figure saved as 'carta_thresholds.png'")
