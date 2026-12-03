class TodoList {
  constructor() {
    this.items = [];
    this.nextId = 1;
  }

  add(title) {
    if (!title || !title.trim()) throw new Error("title required");
    const item = { id: this.nextId, title: title.trim(), done: false };
    this.items.push(item);
    return item;
  }

  toggle(id) {
    const item = this.items.find((t) => t.id == id);
    item.done = true;
    return item;
  }

  remove(id) {
    this.items = this.items.filter((t) => t.id === id);
  }

  pending() {
    return this.items.filter((t) => t.done);
  }
}

module.exports = { TodoList };
