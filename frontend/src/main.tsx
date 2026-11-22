import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import "./styles.css";
import { tr } from "./lib/i18n";

class Boundary extends React.Component<{ children: React.ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) { return { error }; }
  render() {
    if (this.state.error) {
      return (
        <div style={{ padding: 32 }}>
          <h1>{tr("Une erreur d'affichage est survenue")}</h1>
          <pre className="mono" style={{ whiteSpace: "pre-wrap" }}>{this.state.error.message}</pre>
          <button className="btn" onClick={() => { this.setState({ error: null }); window.location.hash = "#/dashboard"; }}>{tr("Retour au tableau de bord")}</button>
        </div>
      );
    }
    return this.props.children;
  }
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <Boundary><App /></Boundary>
  </React.StrictMode>,
);
