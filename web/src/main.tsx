import { createRoot } from "react-dom/client";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import "./index.css";
import App from "./App.tsx";
import Admin from "./routes/admin/Admin.tsx";
import Assist from "./routes/assist/Assist.tsx";
import { AuthProvider } from "./auth/AuthContext.tsx";

createRoot(document.getElementById("root")!).render(
  <BrowserRouter>
    <AuthProvider>
      <Routes>
        <Route path="/" element={<App />} />
        <Route path="/assist" element={<Assist />} />
        <Route path="/admin/*" element={<Admin />} />
      </Routes>
    </AuthProvider>
  </BrowserRouter>,
);
