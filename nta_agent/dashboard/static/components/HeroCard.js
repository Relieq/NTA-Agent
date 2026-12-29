// What a hero is: troop type, stats it adds, skill, strategies. Buttons go in the slot.
export default {
 props:{ h:{type:Object, required:true} },
 template:`<div><div class="row apart keep" style="align-items:flex-start"><div><h3>{{ h.name }}</h3><span class="mu">Hóa thân từ {{ h.pawn_name }}</span></div>
   <span class="tag" :class="{warn:!h.level}" style="flex:none">{{ h.quality }}</span></div>
  <p style="margin:8px 0"><template v-if="h.level">Máu <b>+{{ h.hp }}</b>, công <b>+{{ h.attack }}</b></template><span v-else class="mu">Bức họa chưa tu sửa: không cộng máu và công, không có thao lược.</span></p>
  <p><b>{{ h.skill.name }}</b><br><span class="mu">{{ h.skill.text }}</span></p>
  <template v-if="h.strategies.length"><p style="margin-top:8px"><b>Thao lược</b></p>
   <p v-for="(s,i) in h.strategies" :key="i" class="mu" style="margin-top:4px">{{ s.text }}<template v-if="s.stack>1"> (cộng dồn tối đa {{ s.stack }} tướng)</template></p></template>
  <slot/></div>`
};
