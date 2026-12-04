import { createRouter, createWebHistory } from "vue-router";
import { auth } from "./stores/auth";

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: "/login",
      name: "login",
      component: () => import("./views/LoginView.vue"),
      meta: { public: true },
    },
    {
      path: "/",
      component: () => import("./components/AppLayout.vue"),
      children: [
        { path: "", redirect: "/chat" },
        { path: "chat", name: "chat", component: () => import("./views/ChatView.vue") },
        { path: "knowledge", name: "knowledge", component: () => import("./views/KnowledgeView.vue") },
        {
          path: "models",
          name: "models",
          component: () => import("./views/ModelsView.vue"),
          meta: { adminOnly: true },
        },
        {
          path: "retrieval",
          name: "retrieval",
          component: () => import("./views/RetrievalView.vue"),
          meta: { adminOnly: true },
        },
        {
          path: "members",
          name: "members",
          component: () => import("./views/MembersView.vue"),
          meta: { adminOnly: true },
        },
        {
          path: "audit",
          name: "audit",
          component: () => import("./views/AuditView.vue"),
          meta: { adminOnly: true },
        },
        { path: "profile", name: "profile", component: () => import("./views/ProfileView.vue") },
      ],
    },
    { path: "/:pathMatch(.*)*", redirect: "/chat" },
  ],
});

router.beforeEach((to) => {
  if (to.meta.public) {
    return auth.user ? "/chat" : true;
  }
  if (!auth.user) return "/login";
  if (to.meta.adminOnly && !auth.isAdmin) return "/chat";
  return true;
});
