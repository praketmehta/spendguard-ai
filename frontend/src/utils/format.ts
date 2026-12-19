const CATEGORY_LABELS: Record<string, string> = {
  food_delivery: "Food Delivery",
  groceries: "Groceries",
  transport: "Transport",
  shopping: "Shopping",
  utilities: "Utilities",
  subscriptions: "Subscriptions",
  rent_housing: "Rent & Housing",
  healthcare: "Healthcare",
  entertainment: "Entertainment",
  travel: "Travel",
  finance_emi: "Finance / EMI",
  peer_transfer: "Peer Transfer",
  salary_income: "Salary / Income",
  other: "Other",
};

export const CATEGORY_COLORS: Record<string, string> = {
  food_delivery: "#F43F5E",
  groceries: "#34D399",
  transport: "#38BDF8",
  shopping: "#A78BFA",
  utilities: "#F59E0B",
  subscriptions: "#FB923C",
  rent_housing: "#818CF8",
  healthcare: "#2DD4BF",
  entertainment: "#E879F9",
  travel: "#60A5FA",
  finance_emi: "#F87171",
  peer_transfer: "#94A3B8",
  salary_income: "#10B981",
  other: "#64748B",
};

export function formatCategoryLabel(category: string): string {
  const key = category.trim().toLowerCase();
  if (CATEGORY_LABELS[key]) return CATEGORY_LABELS[key];
  return category
    .replace(/_/g, " ")
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
}

export function getCategoryColor(category: string): string {
  const key = category.trim().toLowerCase();
  return CATEGORY_COLORS[key] ?? "#64748B";
}

export function formatShortDate(iso?: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return new Intl.DateTimeFormat("en-IN", {
    day: "2-digit",
    month: "short",
  }).format(d);
}

export function formatDateTime(iso?: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return new Intl.DateTimeFormat("en-IN", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(d);
}

export function formatMonthLabel(ym: string): string {
  const parts = ym.split("-");
  if (parts.length !== 2) return ym;
  const year = Number(parts[0]);
  const month = Number(parts[1]);
  if (!Number.isFinite(year) || !Number.isFinite(month)) return ym;
  const d = new Date(year, month - 1, 1);
  if (Number.isNaN(d.getTime())) return ym;
  return new Intl.DateTimeFormat("en-IN", {
    month: "short",
    year: "numeric",
  }).format(d);
}

export function formatLatency(ms?: number): string {
  if (ms === undefined || !Number.isFinite(ms)) return "";
  if (ms < 1000) return `${Math.round(ms)}ms`;
  return `${(ms / 1000).toFixed(2)}s`;
}

export function getMerchantInitials(merchant: string): string {
  const clean = merchant
    .replace(/[^a-zA-Z0-9\s]/g, " ")
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (clean.length === 0) return "TX";
  if (clean.length === 1) return clean[0].slice(0, 2).toUpperCase();
  return `${clean[0][0]}${clean[1][0]}`.toUpperCase();
}

export function formatCompactINR(amount: number): string {
  const safe = Number.isFinite(amount) ? amount : 0;
  if (Math.abs(safe) >= 100000) {
    return `₹${(safe / 100000).toFixed(2)}L`;
  }
  if (Math.abs(safe) >= 1000) {
    return `₹${(safe / 1000).toFixed(1)}k`;
  }
  return `₹${Math.round(safe).toLocaleString("en-IN")}`;
}
