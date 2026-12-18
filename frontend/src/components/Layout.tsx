import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { useAuth } from "../auth/auth";
import { IconAccounts, IconBook, IconCheck, IconConsole, IconDashboard, IconKey, IconLogout } from "./Icons";
import { Logo } from "./Brand";

export function Layout() {
  const { logout } = useAuth();
  const navigate = useNavigate();

  return (
    <div className="app">
      <aside className="sidebar">
        <div className="brand">
          <Logo />
          <div className="brand-name">djeli</div>
          <span className="brand-badge">Administration</span>
        </div>

        <nav className="nav">
          <div className="nav-section">Plateforme</div>
          <NavLink to="/" end className={({ isActive }) => `nav-item ${isActive ? "active" : ""}`}>
            <IconDashboard size={18} /> Tableau de bord
          </NavLink>
          <NavLink to="/accounts" className={({ isActive }) => `nav-item ${isActive ? "active" : ""}`}>
            <IconAccounts size={18} /> Comptes
          </NavLink>
          <NavLink to="/comite" className={({ isActive }) => `nav-item ${isActive ? "active" : ""}`}>
            <IconCheck size={18} /> Comité médical
          </NavLink>
          <div className="nav-section">Intégration</div>
          <NavLink to="/demo" className="nav-item">
            <IconConsole size={18} /> Console live
          </NavLink>
          <NavLink to="/dev" className="nav-item">
            <IconKey size={18} /> Portail développeurs
          </NavLink>
          <NavLink to="/docs" className="nav-item">
            <IconBook size={18} /> Documentation
          </NavLink>
        </nav>

        <div className="sidebar-footer">
          <div className="user-row">
            <div className="avatar">A</div>
            <div className="flex-1">
              <div style={{ fontWeight: 600, fontSize: 13 }}>Administrateur</div>
              <div className="subtle">admin@local</div>
            </div>
          </div>
          <button
            className="btn btn-ghost btn-sm btn-block"
            style={{ marginTop: 6, justifyContent: "flex-start" }}
            onClick={() => {
              logout();
              navigate("/login");
            }}
          >
            <IconLogout size={16} /> Déconnexion
          </button>
        </div>
      </aside>

      <main className="main">
        <div className="container">
          <Outlet />
        </div>
      </main>
    </div>
  );
}
