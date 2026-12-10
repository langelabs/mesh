"""Serve a standalone Mesh node using the FastAPI integration."""

from fastapi import FastAPI

from mesh.connections.fastapi import create_mesh_router
from mesh.router import MeshRouter

app = FastAPI(openapi_url=None)
app.include_router(create_mesh_router(MeshRouter()))
