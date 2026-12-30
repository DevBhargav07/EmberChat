import { Shield, Briefcase, Gavel, Headphones, User, Eye, Users } from "lucide-react";

// Each group name gets a matching icon and color tone, so the groups are easy
// to tell apart at a glance on every screen.
const GROUP_RULES = [
  { pattern: /admin|owner|superuser/i, Icon: Shield, tone: "admin" },
  { pattern: /manager|lead|operator/i, Icon: Briefcase, tone: "manager" },
  { pattern: /moderator|\bmod\b/i, Icon: Gavel, tone: "moderator" },
  { pattern: /support|agent|help/i, Icon: Headphones, tone: "support" },
  { pattern: /member|staff|user/i, Icon: User, tone: "member" },
  { pattern: /guest|visitor|viewer/i, Icon: Eye, tone: "guest" },
];

export function getGroupIcon(name = "") {
  const rule = GROUP_RULES.find((r) => r.pattern.test(name));
  return rule || { Icon: Users, tone: "default" };
}

export default function GroupBadge({ name, variant = "pill", className = "", style }) {
  const { Icon, tone } = getGroupIcon(name);
  return (
    <span
      className={`group-badge group-badge-${tone} ${
        variant === "pill" ? "group-badge-pill" : "group-badge-plain"
      } ${className}`}
      style={style}
      title={name}
    >
      <Icon size={12} strokeWidth={2.4} aria-hidden="true" />
      <span className="group-badge-text">{name}</span>
    </span>
  );
}
