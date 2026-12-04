<script setup lang="ts">
import { reactive, ref } from "vue";
import { useRouter } from "vue-router";
import Icon from "../components/Icon.vue";
import { api } from "../api";
import { auth, logout } from "../stores/auth";
import { toast } from "../stores/toast";

const router = useRouter();
const form = reactive({ current_password: "", new_password: "" });
const busy = ref(false);

async function changePassword() {
  if (!form.current_password || !form.new_password) {
    toast.info("请填写当前口令与新口令");
    return;
  }
  busy.value = true;
  try {
    await api.changePassword({
      current_password: form.current_password,
      new_password: form.new_password,
    });
    toast.ok("口令已修改");
    form.current_password = "";
    form.new_password = "";
  } catch (err: any) {
    toast.err(err?.message || "修改失败");
  } finally {
    busy.value = false;
  }
}

async function signOut() {
  await logout();
  router.push("/login");
}
</script>

<template>
  <div class="page" style="max-width: 820px">
    <div class="page-head">
      <div>
        <h2 class="page-title">个人中心</h2>
        <p class="page-sub">账号、工作区与安全设置。</p>
      </div>
    </div>

    <div class="split">
      <section class="card panel">
        <div class="panel-title">账号信息</div>
        <div class="row" style="gap: 14px; margin-bottom: 18px">
          <div class="avatar" style="width: 52px; height: 52px; font-size: 20px">
            {{ auth.displayName.slice(0, 1).toUpperCase() }}
          </div>
          <div>
            <div style="font-size: 16px; font-weight: 650">{{ auth.displayName }}</div>
            <div class="faint">{{ auth.user?.username }}</div>
          </div>
        </div>
        <div class="list-item">
          <div class="list-main">
            <span class="muted">工作区</span>
            <b>{{ auth.workspace?.name }}</b>
          </div>
        </div>
        <div class="list-item">
          <div class="list-main">
            <span class="muted">角色</span>
            <span class="badge" :class="auth.isAdmin ? 'ok' : 'muted'">
              {{ auth.isAdmin ? "WORKSPACE_ADMIN" : "USER" }}
            </span>
          </div>
        </div>
        <div class="list-item">
          <div class="list-main">
            <span class="muted">用户 ID</span>
            <span class="mono">{{ auth.user?.user_id }}</span>
          </div>
        </div>
        <button class="btn danger sm" style="margin-top: 10px" @click="signOut">
          <Icon name="arrow" :size="13" style="transform: rotate(180deg)" /> 退出登录
        </button>
      </section>

      <section class="card panel">
        <div class="panel-title">修改口令</div>
        <div class="field">
          <label>当前口令</label>
          <input v-model="form.current_password" class="input" type="password" autocomplete="current-password" />
        </div>
        <div class="field">
          <label>新口令（15–64 位）</label>
          <input v-model="form.new_password" class="input" type="password" autocomplete="new-password" />
        </div>
        <button class="btn primary sm" :disabled="busy" @click="changePassword">
          <span v-if="busy" class="spin"></span> 保存新口令
        </button>
        <p class="hint" style="margin-top: 12px">
          口令至少 15 位；修改后当前会话仍有效，其他会话会在下次校验时失效。
        </p>
      </section>
    </div>
  </div>
</template>
