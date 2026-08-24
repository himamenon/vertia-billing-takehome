import { HashRouter, Routes, Route, NavLink, Navigate } from "react-router-dom";
import CustomerDashboard from "./pages/CustomerDashboard";
import OpsConsole from "./pages/OpsConsole";

export default function App() {
  return (
    <HashRouter>
      <nav>
        <NavLink to="/customer" className={({ isActive }) => (isActive ? "active" : "")}>
          Customer Dashboard
        </NavLink>
        <NavLink to="/ops" className={({ isActive }) => (isActive ? "active" : "")}>
          Ops Console
        </NavLink>
      </nav>
      <Routes>
        <Route path="/customer/*" element={<CustomerDashboard />} />
        <Route path="/ops/*" element={<OpsConsole />} />
        <Route path="*" element={<Navigate to="/customer" replace />} />
      </Routes>
    </HashRouter>
  );
}
