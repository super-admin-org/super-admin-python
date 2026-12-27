"""The SQLAlchemy models the tests share."""

import datetime as dt
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


post_tags = sa.Table(
    "shop_post_tags", Base.metadata,
    sa.Column("post_id", sa.ForeignKey("shop_posts.id"), primary_key=True),
    sa.Column("tag_id", sa.ForeignKey("shop_tags.id"), primary_key=True),
)


class Category(Base):
    __tablename__ = "shop_categories"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(sa.String(50), unique=True)


class Tag(Base):
    __tablename__ = "shop_tags"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(sa.String(50))


class Post(Base):
    __tablename__ = "shop_posts"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(sa.String(100))
    slug: Mapped[str] = mapped_column(sa.String(100), unique=True)
    body: Mapped[str | None] = mapped_column(sa.Text)
    status: Mapped[str] = mapped_column(sa.Enum("draft", "live", name="shop_status"), default="draft")
    price: Mapped[Decimal | None] = mapped_column(sa.Numeric(8, 2))
    featured: Mapped[bool] = mapped_column(default=False)
    published_at: Mapped[dt.datetime | None]
    category_id: Mapped[int] = mapped_column(sa.ForeignKey("shop_categories.id"))
    category: Mapped[Category] = relationship()
    tags: Mapped[list[Tag]] = relationship(secondary=post_tags)


task_tags = sa.Table(
    "shop_task_tags", Base.metadata,
    sa.Column("task_id", sa.ForeignKey("shop_tasks.id"), primary_key=True),
    sa.Column("tag_id", sa.ForeignKey("shop_tags.id"), primary_key=True),
)


class Task(Base):
    __tablename__ = "shop_tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(sa.String(50))
    note: Mapped[str | None] = mapped_column(sa.Text)
    status: Mapped[str] = mapped_column(sa.Enum("open", "busy", "closed", name="shop_task_status"), default="open")
    points: Mapped[int] = mapped_column(default=0)
    hours: Mapped[Decimal | None] = mapped_column(sa.Numeric(8, 2))
    done: Mapped[bool] = mapped_column(default=False)
    urgent: Mapped[bool] = mapped_column(default=False)
    due: Mapped[dt.date | None]
    made_at: Mapped[dt.datetime | None]
    position: Mapped[int] = mapped_column(default=0)
    category_id: Mapped[int | None] = mapped_column(sa.ForeignKey("shop_categories.id"))
    category: Mapped[Category | None] = relationship()
    tags: Mapped[list[Tag]] = relationship(secondary=task_tags)


class Shelf(Base):
    __tablename__ = "shop_shelves"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(sa.String(50))
    parent_id: Mapped[int | None] = mapped_column(sa.ForeignKey("shop_shelves.id"))
    position: Mapped[int] = mapped_column(default=0)
    lit: Mapped[bool] = mapped_column(default=True)


class Comment(Base):
    __tablename__ = "shop_comments"
    id: Mapped[int] = mapped_column(primary_key=True)
    post_id: Mapped[int] = mapped_column(sa.ForeignKey("shop_posts.id"))
    author: Mapped[str] = mapped_column(sa.String(20))
    approved: Mapped[bool] = mapped_column(default=False)
    post: Mapped[Post] = relationship()


class Event(Base):
    __tablename__ = "shop_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(sa.String(50))
    place: Mapped[str | None] = mapped_column(sa.String(20))
    link: Mapped[str | None] = mapped_column(sa.String(200))
    color: Mapped[str | None] = mapped_column(sa.String(20))
    seats: Mapped[int | None]
    starts_on: Mapped[dt.date | None]
    ends_on: Mapped[dt.date | None]
    cover: Mapped[str | None] = mapped_column(sa.String(200))
    guide: Mapped[str | None] = mapped_column(sa.String(200))
    gallery: Mapped[list | None] = mapped_column(sa.JSON)
    words: Mapped[list | None] = mapped_column(sa.JSON)
    days: Mapped[list | None] = mapped_column(sa.JSON)
    extra: Mapped[dict | None] = mapped_column(sa.JSON)
    address: Mapped[dict | None] = mapped_column(sa.JSON)
    steps: Mapped[list | None] = mapped_column(sa.JSON)


class Note(Base):
    __tablename__ = "shop_notes"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(sa.String(50))
    api_token: Mapped[str | None] = mapped_column(sa.String(50))
    price: Mapped[Decimal | None] = mapped_column(sa.Numeric(8, 2))
    made_at: Mapped[dt.datetime | None]
    extra: Mapped[dict | None] = mapped_column(sa.JSON)
    parent_id: Mapped[int | None] = mapped_column(sa.ForeignKey("shop_notes.id"))
    position: Mapped[int] = mapped_column(default=0)
    admin_user_id: Mapped[int | None]
