const [major, minor] = process.versions.node.split('.').map(Number);

if (!(major >= 24 || (major === 22 && minor >= 12))) {
    console.error(`LabFlow 前端需要 Node.js 22.12+（22.x）或 24+，当前为 ${process.version}。请使用支持的 Node.js 版本后重试。`);
    process.exitCode = 1;
}
