import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { createBrowserRouter, RouterProvider } from "react-router-dom";
import App from "./App";
import TeamPage from "./pages/TeamPage";
import TeamsPage from "./pages/TeamsPage";
import "./index.css";

const root = document.getElementById("root");
if (!root) throw new Error("Missing application root");

const router = createBrowserRouter(
  [
    {
      element: <App />,
      children: [
        { index: true, element: <TeamsPage /> },
        { path: "teams/:groupId", element: <TeamPage /> },
        { path: "*", element: <p>Page not found.</p> },
      ],
    },
  ],
  { basename: import.meta.env.BASE_URL },
);

createRoot(root).render(
  <StrictMode>
    <RouterProvider router={router} />
  </StrictMode>,
);
