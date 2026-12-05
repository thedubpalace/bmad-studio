import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router";

import { App } from "./App";
import { routerBasename } from "./api/client";
import { SessionProvider } from "./auth/SessionContext";
import "./styles/tokens.css";
import "./styles/app.css";
import "./styles/flow-editor.css";
import "./styles/bmad.css";
import "./styles/agents.css";
import "./styles/git.css";
import "./styles/defects.css";

const root = document.getElementById("root");
if (root) {
  createRoot(root).render(
    <StrictMode>
      <BrowserRouter basename={routerBasename()}>
        <SessionProvider>
          <App />
        </SessionProvider>
      </BrowserRouter>
    </StrictMode>,
  );
}
