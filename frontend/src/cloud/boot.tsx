import React from "react";
import ReactDOM from "react-dom/client";
import { Boundary } from "../ui/Boundary";
import App from "./App";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <Boundary><App /></Boundary>
  </React.StrictMode>,
);
