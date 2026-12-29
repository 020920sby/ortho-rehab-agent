// Run against scripts.demo_offline only. No access to a live patient database.
import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import { readFile, mkdir } from 'node:fs/promises';
import { join } from 'node:path';

const base = 'http://127.0.0.1:' + Number(process.argv[2] || 4180);
const marker = await fetch(base + '/api/v1/demo', { redirect: 'error' });
assert.deepEqual(await marker.json(), { mode: 'synthetic', storage: 'temporary' });
const output = process.env.SCREENSHOTS;
if (output) await mkdir(output, { recursive: true });
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'chrome', headless: true });
try {
  for (const [width, height] of [[1380, 900], [390, 844], [820, 910], [320, 660]]) {
    const page = await browser.newPage({ viewport: { width, height }, locale: 'zh-CN' });
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    page.setDefaultTimeout(12000);
    await page.route('**/*', route => new URL(route.request().url()).origin === base
      ? route.continue() : route.abort());
    const pid = '测试' + width + '-' + Date.now().toString().slice(-4);
    const button = name => page.getByRole('button', { name, exact: true });
    async function shot(name) {
      const overflow = await page.evaluate(() =>
        [...document.querySelectorAll('html, main, .screen, .workspace, .panel')].filter(el => el.scrollWidth > el.clientWidth + 1).map(el => el.className));
      assert.deepEqual(overflow, [], name + ' overflow at ' + width);
      if (output) await page.screenshot({ path: join(output, name + width + '.png') });
    }
    try {
      await page.goto(base);
      await button('选择已有档案').waitFor();
      await shot('welcome');
      await page.getByRole('button', { name: /手动创建/ }).click();
      await page.getByPlaceholder('例如：P001').fill(pid);
      await page.getByRole('combobox').click();
      await page.getByRole('option', { name: /TKA/ }).click();
      await page.locator('input[type=date]').fill(new Date(Date.now() - 12 * 864e5).toISOString().slice(0, 10));
      await button('创建并进入').click();
      await button('去打卡').waitFor();
      await page.reload();
      await page.getByText('尚未评估', { exact: true }).waitFor();
      await shot('overview');
      await page.getByRole('button', { name: /用药记录/ }).click();
      await page.getByText('暂无可执行用药清单', { exact: true }).waitFor();
      await button('返回总览').click();
      await page.getByRole('button', { name: /医嘱记录/ }).click();
      await page.getByText('暂无医嘱记录').waitFor();
      await button('返回上一页').click();
      await button('康复进度').click();
      await page.getByText('暂无测量记录').waitFor();
      assert(await button('导出 CSV').isDisabled());
      await button('返回总览').click();
      await button('去打卡').click();
      await button('提交今日打卡').waitFor();
      assert(await button('提交今日打卡').isDisabled());
      await shot('checkin');
      await button('0').click();
      await page.getByLabel('关节活动度').fill('屈曲90度');
      await page.getByLabel('行走能力').selectOption('walker');
      await button('提交今日打卡').click();
      await button('更新今日康复计划').click();
      await page.getByText(/计划已更新/).waitFor();
      await button('返回总览').click();
      await button('查看训练').click();
      await button('开始计时').click();
      await shot('timer');
      await button('确认已完成').waitFor();
      const training = async () => (await page.request.get(base + '/api/v1/patient/' + pid + '/exercises')).json();
      const before = await training();
      assert.equal(before.exercises[0].completed, false);
      await button('确认已完成').click();
      await button('已全部记录，返回总览').click();
      await page.getByText('已完成 1 / 1 项').waitFor();
      await button('康复进度').click();
      await page.getByText(/目前只有一次测量/).waitFor();
      const download = page.waitForEvent('download');
      await button('导出 CSV').click();
      assert.match(await readFile(await (await download).path(), 'utf8'), /,0,90,已全部完成/);
      await button('返回总览').click();
      await button('切换档案').click();
      await button('选择已有档案').click();
      await page.getByRole('dialog').getByText(pid).click();
      await page.getByText('已完成 1 / 1 项').waitFor();
      await shot('record');
      await button('AI 康复管家').click();
      await page.getByPlaceholder('输入您的康复问题...').fill('突然胸痛');
      await button('发送问题').click();
      await page.getByText(/平台未通知医生/).waitFor();
      await button('今日总览').click();
      await page.getByText(/紧急风险，请立即/).waitFor();
      assert.equal((await training()).blocked, true);
      const stale = await page.request.post(base + '/api/v1/patient/' + pid + '/exercises/complete', {
        data: { plan_id: before.plan_id, plan_version: before.plan_version,
          exercise_id: before.exercises[0].id, exercise_key: before.exercises[0].exercise_key },
      });
      assert.equal(stale.status(), 409);
      assert.equal(await button('查看训练').count(), 0);
      await shot('alert');
      assert.deepEqual(errors, []);
      console.log(width, 'OK');
    } catch (err) {
      console.error('width', width, errors, (await page.locator('body').innerText()).slice(-700));
      throw err;
    } finally { await page.close(); }
  }
} finally { await browser.close(); }
