<template>
  <el-config-provider>
    <router-view />
    <!-- 全站页脚：套 Layout 的页面由 Layout.vue 渲染，这里兜底登录/注册/首页/门户/全屏答题/404 等独立页面 -->
    <SiteFooter v-if="showSiteFooter" />
    <!-- 全局右键菜单：整站单例，任意页面调 openMenu 即弹（v7.59） -->
    <ContextMenu />
  </el-config-provider>
</template>

<script setup>
// 主题切换由 stores/theme.js 通过 html.dark class + style.css 自定义变量实现;
// el-config-provider 无 theme prop(旧 Element UI 写法),已移除以消除 console 警告。
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import ContextMenu from './components/ContextMenu.vue'
import SiteFooter from './components/SiteFooter.vue'

const route = useRoute()

// Layout（路径 '/'）内部自带页脚；首页 Home.vue 有自己的整站页脚（已含备案号），
// 其余独立页面统一由这里渲染，保证登录页/注册页/门户/全屏答题/404 也都有备案号。
const showSiteFooter = computed(() => {
  const inLayout = route.matched.some(r => r.path === '/')
  return !inLayout && route.meta?.siteFooter !== false
})
</script>

<style>
* { margin: 0; padding: 0; box-sizing: border-box; }
</style>
