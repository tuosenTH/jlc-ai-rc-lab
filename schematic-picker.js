// Shared by the workbench, editor and target-driven analysis.
async function importSchematicFolder(post, path, folder) {
  const result = await post(path, {...folder, schematicGroup: null});
  if (!result.schematicGroups) return result;

  const dialog = document.createElement('dialog');
  dialog.id = 'schematicPicker';
  dialog.setAttribute('aria-labelledby', 'schematicPickerTitle');
  dialog.style.cssText = 'max-width:min(460px,90vw);border:1px solid #becce0;border-radius:12px;padding:22px;color:#203756;background:white;box-shadow:0 16px 60px #16294735';
  const title = document.createElement('h2');
  title.id = 'schematicPickerTitle';
  title.textContent = '选择原理图组';
  title.style.cssText = 'margin:0 0 8px;font-size:18px;color:inherit';
  const note = document.createElement('p');
  note.textContent = '同组图页一起导入，保留跨页连接。';
  note.style.cssText = 'margin:0 0 16px;color:#516883;font-size:14px';
  dialog.append(title, note);
  for (const group of result.schematicGroups) {
    const option = document.createElement('button');
    option.type = 'button';
    option.style.cssText = 'display:block;width:100%;height:auto;text-align:left;white-space:normal;overflow-wrap:anywhere;padding:12px;margin:8px 0;border:1px solid #c6d4e8;background:#f5f8fc;color:#194e96;border-radius:6px;font-size:15px;cursor:pointer';
    const pages = document.createElement('span');
    pages.style.cssText = 'display:block;color:#546780;font-size:13px;margin-top:5px';
    pages.textContent = group.pages.length+' 页 · '+group.pages.join('、');
    option.append(group.name, pages);
    option.onclick = () => dialog.close(group.name);
    dialog.append(option);
  }
  const cancel = document.createElement('button');
  cancel.type = 'button';
  cancel.textContent = '取消';
  cancel.style.cssText = 'display:block;margin:16px 0 0 auto';
  cancel.onclick = () => dialog.close();
  dialog.append(cancel);
  document.body.append(dialog);
  const selected = await new Promise(resolve => {
    dialog.onclose = () => resolve(dialog.returnValue);
    dialog.showModal();
  });
  dialog.remove();
  if (!selected) throw Error('已取消选择原理图组。');
  return post(path, {...folder, schematicGroup: selected});
}

async function importVersionedFile(file) {
  return importSchematicFolder(async (path, body) => {
    const response = await fetch(path, {method:'POST', body:file,
      headers:{'X-RC-Schematic':encodeURIComponent(body.schematicGroup || '')}});
    const result = await response.json();
    if (!response.ok || result.error) throw Error(result.error || '图纸导入失败');
    return result;
  }, '/import-native-eprj2', {});
}
