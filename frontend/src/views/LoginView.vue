<script setup lang="ts">
import { reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { api } from "../api";
import { login, registerAdmin } from "../stores/auth";
import { ApiError } from "../api/http";

const router = useRouter();
const tab = ref<"login" | "register" | "admin">("login");
const error = ref("");
const notice = ref("");
const busy = ref(false);

const loginForm = reactive({ username: "", password: "" });
const registerForm = reactive({ username: "", password: "", display_name: "" });
const adminForm = reactive({
  username: "",
  password: "",
  display_name: "",
  workspace_name: "",
  admin_code: "",
});

function switchTab(next: "login" | "register" | "admin") {
  tab.value = next;
  error.value = "";
  notice.value = "";
}

function describe(err: unknown) {
  if (err instanceof ApiError) {
    const map: Record<string, string> = {
      INVALID_CREDENTIALS: "用户名或口令不正确",
      ACCOUNT_PENDING: "账号待管理员审核",
      ACCOUNT_REJECTED: "账号审核未通过",
      RATE_LIMITED: "尝试过于频繁，请稍后再试",
      USERNAME_TAKEN: "用户名已被占用",
      ADMIN_CODE_INVALID: "管理员验证码不正确",
      FORBIDDEN: "没有权限执行该操作",
    };
    return map[err.code] || err.message;
  }
  return err instanceof Error ? err.message : String(err);
}

async function submitLogin() {
  error.value = "";
  notice.value = "";
  busy.value = true;
  try {
    await login(loginForm.username.trim(), loginForm.password);
    router.push("/chat");
  } catch (err) {
    error.value = describe(err);
  } finally {
    busy.value = false;
  }
}

async function submitRegister() {
  error.value = "";
  notice.value = "";
  busy.value = true;
  try {
    await api.register({
      username: registerForm.username.trim(),
      password: registerForm.password,
      display_name: registerForm.display_name.trim() || undefined,
    });
    notice.value = "注册已受理，等待工作区管理员审核通过后即可登录。";
    registerForm.username = "";
    registerForm.password = "";
    registerForm.display_name = "";
  } catch (err) {
    error.value = describe(err);
  } finally {
    busy.value = false;
  }
}

async function submitAdmin() {
  error.value = "";
  notice.value = "";
  busy.value = true;
  try {
    await registerAdmin({
      username: adminForm.username.trim(),
      password: adminForm.password,
      display_name: adminForm.display_name.trim() || undefined,
      workspace_name: adminForm.workspace_name.trim(),
      admin_code: adminForm.admin_code.trim(),
    });
    router.push("/chat");
  } catch (err) {
    error.value = describe(err);
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <div class="login-shell">
    <div class="login-card">
      <div class="login-logo">
        <img src="/logo.png" alt="PyKnora" class="login-logo-img" />
      </div>
      <p class="hint" style="margin: 8px 0 0">可信知识问答 · 每条结论均可溯源核验</p>

      <div class="login-tabs">
        <button :class="{ active: tab === 'login' }" @click="switchTab('login')">登录</button>
        <button :class="{ active: tab === 'register' }" @click="switchTab('register')">注册</button>
        <button :class="{ active: tab === 'admin' }" @click="switchTab('admin')">开通管理员</button>
      </div>

      <p v-if="error" class="login-error">{{ error }}</p>
      <p v-if="notice" class="login-ok">{{ notice }}</p>

      <form v-if="tab === 'login'" @submit.prevent="submitLogin">
        <div class="field">
          <label>用户名</label>
          <input v-model="loginForm.username" class="input" autocomplete="username" placeholder="请输入用户名" />
        </div>
        <div class="field">
          <label>口令</label>
          <input
            v-model="loginForm.password"
            class="input"
            type="password"
            autocomplete="current-password"
            placeholder="请输入口令"
          />
        </div>
        <button class="btn primary" style="width: 100%; padding: 11px" :disabled="busy">
          <span v-if="busy" class="spin"></span>
          {{ busy ? "登录中" : "登录" }}
        </button>
      </form>

      <form v-else-if="tab === 'register'" @submit.prevent="submitRegister">
        <div class="field">
          <label>用户名</label>
          <input v-model="registerForm.username" class="input" placeholder="用于登录的用户名" />
        </div>
        <div class="field">
          <label>口令</label>
          <input
            v-model="registerForm.password"
            class="input"
            type="password"
            placeholder="15–64 位，建议包含大小写与符号"
          />
        </div>
        <div class="field">
          <label>显示名（可选）</label>
          <input v-model="registerForm.display_name" class="input" placeholder="界面显示的名字" />
        </div>
        <button class="btn primary" style="width: 100%; padding: 11px" :disabled="busy">
          <span v-if="busy" class="spin"></span>
          {{ busy ? "提交中" : "提交注册" }}
        </button>
        <p class="hint" style="margin-top: 10px">
          注册后账号为「待审核」，需所在工作区管理员审核通过后才能登录。
        </p>
      </form>

      <form v-else @submit.prevent="submitAdmin">
        <div class="field">
          <label>管理员用户名</label>
          <input v-model="adminForm.username" class="input" placeholder="新管理员登录名" />
        </div>
        <div class="field">
          <label>口令</label>
          <input
            v-model="adminForm.password"
            class="input"
            type="password"
            placeholder="15–64 位，建议包含大小写与符号"
          />
        </div>
        <div class="field">
          <label>工作区名称</label>
          <input v-model="adminForm.workspace_name" class="input" placeholder="例如：研发中心工作区" />
        </div>
        <div class="field">
          <label>管理员验证码</label>
          <input v-model="adminForm.admin_code" class="input" placeholder="由部署方提供" />
        </div>
        <button class="btn primary" style="width: 100%; padding: 11px" :disabled="busy">
          <span v-if="busy" class="spin"></span>
          {{ busy ? "创建中" : "创建管理员并登录" }}
        </button>
      </form>
    </div>
  </div>
</template>
