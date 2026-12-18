<template>
  <!-- 全站页脚：备案号 + 管局链接（普通文档流内的页脚，不浮动、不遮挡内容） -->
  <footer class="site-footer">
    <div class="site-footer-inner">
      <span class="site-footer-copy">© {{ year }} 个人作业</span>
      <a
        class="site-footer-icp"
        href="https://beian.miit.gov.cn/#/Integrated/index"
        target="_blank"
        rel="noopener noreferrer"
        title="工业和信息化部政务服务平台 · ICP/IP地址/域名信息备案管理系统"
      >京ICP备2026078201号</a>
    </div>
  </footer>
</template>

<script setup>
const year = new Date().getFullYear()
</script>

<style scoped>
.site-footer {
  flex-shrink: 0;
  width: 100%;
  padding: 14px 16px calc(14px + env(safe-area-inset-bottom));
  border-top: 1px solid var(--border-color, #e2e8f0);
  font-size: 13px;
  line-height: 1.6;
  color: var(--text-light, #94a3b8);
  text-align: center;
}

.site-footer-inner {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: 6px 16px;
}

.site-footer-copy {
  white-space: nowrap;
}

.site-footer-icp {
  color: var(--text-muted, #64748b);
  text-decoration: none;
  white-space: nowrap;
  transition: color 0.2s ease;
}

.site-footer-icp:hover {
  color: #6366f1;
  text-decoration: underline;
}

@media (max-width: 768px) {
  .site-footer {
    padding: 12px 14px calc(12px + env(safe-area-inset-bottom));
    font-size: 12px;
  }

  .site-footer-inner {
    flex-direction: column;
    gap: 2px;
  }
}
</style>
