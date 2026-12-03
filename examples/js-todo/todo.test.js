const test = require("node:test");
const assert = require("node:assert/strict");
const { TodoList } = require("./todo");

test("ids are unique", () => {
  const l = new TodoList();
  const a = l.add("a");
  const b = l.add("b");
  assert.notEqual(a.id, b.id);
});

test("toggle flips done both ways", () => {
  const l = new TodoList();
  const a = l.add("a");
  l.toggle(a.id);
  assert.equal(a.done, true);
  l.toggle(a.id);
  assert.equal(a.done, false);
});

test("toggle unknown id throws", () => {
  const l = new TodoList();
  assert.throws(() => l.toggle(42), /not found/);
});

test("remove deletes only that item", () => {
  const l = new TodoList();
  const a = l.add("a");
  l.add("b");
  l.remove(a.id);
  assert.deepEqual(l.items.map((t) => t.title), ["b"]);
});

test("pending lists unfinished items", () => {
  const l = new TodoList();
  const a = l.add("a");
  l.add("b");
  l.toggle(a.id);
  assert.deepEqual(l.pending().map((t) => t.title), ["b"]);
});
