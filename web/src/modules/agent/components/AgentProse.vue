<script setup lang="ts">
/** 把 Agent 的 markdown 回答渲染成结构化块（不用 v-html，无 XSS 面）。 */
import { computed } from 'vue'

import { toBlocks } from '../prose'

const props = defineProps<{ text: string }>()

const blocks = computed(() => toBlocks(props.text))
</script>

<template>
  <div class="ag-prose">
    <template v-for="(block, index) in blocks" :key="index">
      <h3 v-if="block.type === 'h'" :style="{ paddingLeft: `${(block.level - 3) * 12}px` }">
        {{ block.text }}
      </h3>
      <p v-else-if="block.type === 'p'">{{ block.text }}</p>
      <ul v-else-if="block.type === 'ul'">
        <li v-for="(item, i) in block.items" :key="i">{{ item }}</li>
      </ul>
      <ol v-else-if="block.type === 'ol'">
        <li v-for="(item, i) in block.items" :key="i">{{ item }}</li>
      </ol>
      <blockquote v-else-if="block.type === 'quote'">{{ block.text }}</blockquote>
      <pre v-else-if="block.type === 'code'">{{ block.text }}</pre>
      <table v-else-if="block.type === 'table'">
        <thead>
          <tr>
            <th v-for="(cell, i) in block.head" :key="i">{{ cell }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(row, r) in block.rows" :key="r">
            <td v-for="(cell, c) in row" :key="c">{{ cell }}</td>
          </tr>
        </tbody>
      </table>
      <hr v-else-if="block.type === 'hr'" />
    </template>
  </div>
</template>
