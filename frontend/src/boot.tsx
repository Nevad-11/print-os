import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import { Boundary } from "./ui/Boundary";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <Boundary><App /></Boundary>
  </React.StrictMode>,
);
