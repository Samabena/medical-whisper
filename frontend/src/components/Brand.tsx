// Marque Djeli, commune à toutes les pages (console, portail, documentation, administration).
import { Link } from "react-router-dom";
import { useAuth } from "../auth/auth";

export function Logo({ size = 30 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 34 34" aria-hidden="true">
      <circle cx="17" cy="17" r="16" fill="#0E4F4C" />
      <path d="M10 17a7 7 0 0 1 14 0M13 17a4 4 0 0 1 8 0" fill="none" stroke="#F6F1E8" strokeWidth="2" strokeLinecap="round" />
      <circle cx="17" cy="17" r="1.8" fill="#E07A4F" />
    </svg>
  );
}

/** Retour à l'administration depuis une page publique ; invisible pour un intégrateur. */
export function AdminLink() {
  const { authenticated } = useAuth();
  return authenticated ? <Link to="/" className="dj-btn dj-btn-ghost">Administration</Link> : null;
}
